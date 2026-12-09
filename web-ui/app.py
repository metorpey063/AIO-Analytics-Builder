"""
AIO Analytics Builder — Web UI
Local web server providing a visual, guided experience for building demo assets.
"""

import json
import os
import re
import sys
import subprocess
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlparse
from flask import Flask, render_template, request, jsonify, Response, abort, redirect, send_file

# Add parent directory so we can import AIO modules
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from progress import ProgressChannel, prune as _prune_channels

app = Flask(__name__)
app.secret_key = os.urandom(24)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config.json"
DEMOS_ROOT = PROJECT_ROOT / "demos"


# ---------------------------------------------------------------------------
# Request guards
# ---------------------------------------------------------------------------
# The server holds org credentials and can write to orgs, so only the local browser may talk
# to it. Two checks:
#   Host   — must be a loopback name. Stops DNS rebinding (a remote page whose hostname is
#            re-pointed at 127.0.0.1 would otherwise be same-origin with this server).
#   Origin — API calls must come from this app's own pages. Stops any other site open in the
#            browser from firing requests at localhost (CSRF).
# Non-browser clients (curl, tests, the launcher) send neither Origin nor Sec-Fetch-Site and
# are allowed: they already run as the local user.
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


def _hostname(netloc: str) -> str:
    try:
        return (urlparse("//" + netloc).hostname or "").lower()
    except ValueError:
        return ""


@app.before_request
def _guard_request():
    if _hostname(request.host) not in LOCAL_HOSTS:
        abort(403, "AIO only answers on localhost.")
    is_api = request.path.startswith("/api/")
    if is_api or request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("Origin")
        if origin is not None:
            # Must be this server's own origin; another local port is still another site
            if urlparse(origin).netloc.lower() != request.host.lower():
                abort(403, "Cross-site request blocked.")
        elif request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            abort(403, "Cross-site request blocked.")
    # Demo folder names arrive in URLs; never let one walk out of demos/.
    # (Flask's own /static/<path:filename> route takes sub-paths and is already confined.)
    if request.endpoint == "static":
        return
    for arg in ("slug", "filename"):
        value = (request.view_args or {}).get(arg)
        if value is not None and not _safe_name(value):
            abort(404)


def _safe_name(name) -> bool:
    """A single visible path component: no separators, no '.' or '..', no control characters."""
    return (isinstance(name, str) and 0 < len(name) <= 150 and not name.startswith(".")
            and not any(c in name for c in "/\\") and all(ord(c) >= 32 for c in name))


def _config_txn(view):
    """Run a quick handler that loads, changes and saves config.json under the config lock,
    so a token refresh on a build thread can't be overwritten by a stale copy (or the reverse).
    Only for handlers that don't wait on the network or the browser."""
    import functools

    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        from connections import config_lock
        with config_lock():
            return view(*args, **kwargs)
    return wrapped


def _demo_dir(slug) -> Path:
    """demos/<slug>, or ValueError if the name would resolve anywhere else."""
    if not _safe_name(slug):
        raise ValueError("Invalid demo name")
    d = DEMOS_ROOT / slug
    if d.resolve().parent != DEMOS_ROOT.resolve():
        raise ValueError("Invalid demo name")
    return d


_commit_count_cache = None


def _commit_count():
    """Build number shown in the footer. Read from git once: it only changes with an update,
    and an update restarts the server. (It used to run `git` on every page load.)"""
    global _commit_count_cache
    if _commit_count_cache is None:
        try:
            import subprocess
            git_env = {**os.environ, "PATH": os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin:/usr/bin"}
            _commit_count_cache = subprocess.check_output(
                ["git", "rev-list", "--count", "HEAD"],
                cwd=str(PROJECT_ROOT), stderr=subprocess.DEVNULL, env=git_env,
            ).decode().strip()
        except Exception:
            _commit_count_cache = "—"
    return _commit_count_cache


@app.context_processor
def inject_connection_status():
    """Make has_tableau / has_salesforce / version available in every template."""
    config = _load_config()
    version = ""
    version_path = PROJECT_ROOT / "VERSION"
    if version_path.exists():
        version = version_path.read_text().strip()
    commit_count = _commit_count()
    return {
        "has_tableau": bool(config.get("tableau", {}).get("pat_secret")),
        "has_salesforce": bool(config.get("salesforce", {}).get("refresh_token")),
        "app_version": version,
        "commit_count": commit_count,
    }

# ---------------------------------------------------------------------------
# SSE progress streaming
# ---------------------------------------------------------------------------
progress_queues: dict[str, ProgressChannel] = {}


JOB_LOG = {}   # build id -> recent progress lines, kept for the assistant (the SSE queue is consumed as it streams)


def send_progress(build_id: str, stage: str, message: str, pct: int = -1):
    """Push a progress event to the SSE stream for a given build."""
    q = progress_queues.get(build_id)
    if q:
        q.put({"stage": stage, "message": message, "pct": pct})
    if stage != "heartbeat":
        log = JOB_LOG.setdefault(build_id, {"started": time.strftime("%H:%M:%S"), "lines": [], "state": "running"})
        log["lines"] = (log["lines"] + [f"[{stage}] {message}"])[-300:]
        if stage in ("done", "error"):
            log["state"] = stage
        while len(JOB_LOG) > 20:
            JOB_LOG.pop(next(iter(JOB_LOG)))


# ---------------------------------------------------------------------------
# Routes — Pages
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    config = _load_config()
    has_tableau = bool(config.get("tableau", {}).get("pat_secret"))
    has_salesforce = bool(config.get("salesforce", {}).get("refresh_token"))
    changelog = _parse_changelog(limit=5)
    return render_template("index.html", has_tableau=has_tableau, has_salesforce=has_salesforce,
                           changelog=changelog, roadmap=_roadmap_fallback())


@app.route("/setup")
def setup():
    from connections import load_full_config, set_active_profile
    edit_key = request.args.get("profile")
    is_editing = bool(edit_key)
    full = load_full_config()

    if edit_key and edit_key in full.get("profiles", {}):
        set_active_profile(full, edit_key)
        config = _load_config()
        active_conn = full["profiles"][edit_key]
        active_label = active_conn.get("label", "")
        tc = active_conn.get("tableau", {})
        sf = active_conn.get("salesforce", {})
    else:
        config = {"tableau": {}, "salesforce": {}}
        active_label = ""
        edit_key = ""
        tc = {}
        sf = {}

    return render_template("setup.html", config=config,
                           edit_profile_key=edit_key or "",
                           edit_profile_label=active_label,
                           is_editing=is_editing,
                           edit_has_tableau=bool(tc.get("pat_secret") and tc.get("site_name")),
                           edit_has_salesforce=bool(sf.get("refresh_token") and sf.get("client_id")))


@app.route("/build")
def build():
    config = _load_config()
    has_tableau = bool(config.get("tableau", {}).get("pat_secret"))
    has_salesforce = bool(config.get("salesforce", {}).get("refresh_token"))
    return render_template("build.html", has_tableau=has_tableau, has_salesforce=has_salesforce)


@app.route("/close-loop/<slug>")
def close_loop_page(slug):
    """Standalone Phase 6 page for a completed demo build."""
    import json as _json
    cp_path = PROJECT_ROOT / "demos" / slug / f"{slug}_checkpoint.json"
    if not cp_path.exists():
        return f"Demo '{slug}' not found", 404
    cp = _json.loads(cp_path.read_text())
    story = cp.get("story", {})
    return render_template("close_loop.html",
                           slug=slug,
                           company=story.get("company", slug),
                           headline=story.get("headline", ""),
                           primary_metric=story.get("primary_metric", ""),
                           dimensions=story.get("dimensions", []),
                           entity_field=story.get("entity_field", ""))


@app.route("/connections")
def connections():
    from connections import load_full_config
    full = load_full_config()
    active_sf = full.get("active_salesforce")
    active_tc = full.get("active_tableau_cloud")

    tableau_conns = []
    salesforce_conns = []
    for key, p in full.get("profiles", {}).items():
        tc = p.get("tableau", {})
        sf = p.get("salesforce", {})
        if tc.get("pat_secret") and tc.get("site_name"):
            tableau_conns.append({
                "key": key,
                "label": p.get("label", key),
                "active": key == active_tc,
                "server": tc.get("server_url", ""),
                "site": tc.get("site_name", ""),
                "has_pat": bool(tc.get("pat_secret")),
            })
        if sf.get("refresh_token") and (sf.get("client_id") or sf.get("data_cloud_domain")):
            salesforce_conns.append({
                "key": key,
                "label": p.get("label", key),
                "active": key == active_sf,
                "login_url": sf.get("sf_login_url", ""),
                "dc_domain": sf.get("data_cloud_domain", ""),
                "connector": sf.get("ingestion_connector_name", ""),
                "has_eca": bool(sf.get("client_id")),
                "has_oauth": bool(sf.get("refresh_token")),
                "has_connector": bool(sf.get("ingestion_connector_name") or sf.get("connector_sf_id")),
                "has_dc_domain": bool(sf.get("data_cloud_domain")),
                "has_mcp": bool(sf.get("mcp_client_id")),
            })

    return render_template("connections.html",
                           tableau_conns=tableau_conns,
                           salesforce_conns=salesforce_conns,
                           active_sf=active_sf,
                           active_tc=active_tc)


@app.route("/demos")
def demos():
    demos_dir = PROJECT_ROOT / "demos"
    demo_list = []
    if demos_dir.exists():
        for d in sorted(demos_dir.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                checkpoint = d / f"{d.name}_checkpoint.json"
                info = {"slug": d.name, "path": str(d)}
                if checkpoint.exists():
                    try:
                        cp = json.loads(checkpoint.read_text())
                        info["company"] = cp.get("company", d.name)
                        info["build_date"] = cp.get("build_date", "")
                        # Show all output types that were built
                        types = []
                        if cp.get("pulse_done"): types.append("pulse")
                        if cp.get("sdm_done") or cp.get("viz_done"): types.append("next")
                        if cp.get("crma_dataset_id") or cp.get("crma_dashboard_id"): types.append("crma")
                        info["build_type"] = ", ".join(types) if types else cp.get("build_type", "unknown")
                        info["build_types"] = types
                    except json.JSONDecodeError:
                        info["company"] = d.name
                else:
                    info["company"] = d.name

                # Ensure build_date always includes time
                import datetime
                bd = info.get("build_date", "")
                if not bd:
                    mtime = d.stat().st_mtime
                    info["build_date"] = datetime.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
                elif len(bd) == 10:
                    # Date-only from older checkpoint — append time from folder mtime
                    mtime = d.stat().st_mtime
                    info["build_date"] = bd + " " + datetime.datetime.fromtimestamp(mtime).strftime("%H:%M")

                walkthroughs = sorted(list(d.glob("*walkthrough*.html")) + list(d.glob("*walkthrough*.docx")))
                info["walkthroughs"] = [{"name": w.name, "slug": d.name} for w in walkthroughs]

                demo_list.append(info)

    # Sort by build date (most recent first), then by name
    demo_list.sort(key=lambda x: x.get("build_date", ""), reverse=True)
    return render_template("demos.html", demos=demo_list)


@app.route("/api/demos/<slug>/concierge", methods=["POST"])
def retry_concierge(slug):
    """Re-ask a Tableau Next demo's Concierge questions and update its walkthrough."""
    demo_dir = PROJECT_ROOT / "demos" / slug
    if not (demo_dir / f"{slug}_checkpoint.json").exists():
        return jsonify({"ok": False, "error": "Demo not found"})
    from builder import recapture_concierge
    try:
        res = recapture_concierge(slug, str(demo_dir))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:300]})
    return jsonify({"ok": res["captured"] > 0, **res})


@app.route("/api/demos/<slug>/pulse-insights", methods=["POST"])
def retry_pulse_insights(slug):
    """Ask a Pulse demo's questions to Pulse's AI again and update its walkthrough."""
    demo_dir = PROJECT_ROOT / "demos" / slug
    if not (demo_dir / f"{slug}_checkpoint.json").exists():
        return jsonify({"ok": False, "error": "Demo not found"})
    from builder import recapture_pulse
    try:
        res = recapture_pulse(slug, str(demo_dir))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:300]})
    return jsonify({"ok": res["captured"] > 0, **res})


@app.route("/api/demos/<slug>/pictures", methods=["POST"])
def retake_pictures(slug):
    """Picture a demo's dashboards/workbook again and update its walkthrough (read-only in the org/site)."""
    demo_dir = PROJECT_ROOT / "demos" / slug
    if not (demo_dir / f"{slug}_checkpoint.json").exists():
        return jsonify({"ok": False, "error": "Demo not found"})
    from builder import take_walkthrough_pictures
    lines = []
    with open(demo_dir / f"{slug}_checkpoint.json") as f:
        cp = json.load(f)
    shots = take_walkthrough_pictures(slug, str(demo_dir), cp, _LineSink(lines))
    return jsonify({"ok": bool(shots), "count": len(shots), "log": lines,
                    "error": None if shots else (next((l for l in reversed(lines) if "skipped" in l or "No pictures" in l),
                                                      "Nothing to picture"))})


class _LineSink:
    """A stand-in progress queue that keeps the messages (builder.progress puts dicts)."""
    def __init__(self, lines):
        self.lines = lines

    def put(self, m):
        self.lines.append(m.get("message", ""))


@app.route("/api/demos/<slug>/delete", methods=["POST"])
def delete_demo(slug):
    """Delete a demo folder and optionally clean up remote assets."""
    import shutil
    try:
        demos_dir = _demo_dir(slug)
    except ValueError:
        return jsonify({"ok": False, "error": "Demo not found"}), 404
    if not demos_dir.is_dir():
        return jsonify({"ok": False, "error": "Demo not found"})

    data = request.get_json(silent=True) or {}
    delete_remote = data.get("delete_remote", False)
    remote_results = []

    if delete_remote:
        cp_path = demos_dir / f"{slug}_checkpoint.json"
        if cp_path.exists():
            try:
                cp = json.loads(cp_path.read_text())
                remote_results = _delete_remote_assets(cp)
            except Exception as e:
                remote_results.append(f"Error reading checkpoint: {e}")

    try:
        shutil.rmtree(str(demos_dir))
        return jsonify({"ok": True, "remote_results": remote_results})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "remote_results": remote_results})


def _demo_connection(cp, output):
    """(profile key, config, error) for the connection a demo's output was built in.

    The checkpoint records the connection; deletes must go to that org or site, not to
    whichever connection happens to be active now. Checkpoints from before this was recorded
    have no key and fall back to the active connection, as they always did.
    """
    from connections import load_config, load_full_config
    key = cp.get(f"_{output}_profile_key")
    if not key and (output != "pulse" or cp.get("build_type") == "pulse"):
        key = cp.get("_profile_key")   # older checkpoints: one key, the build's main connection
    conn_type = "tableau_cloud" if output == "pulse" else "salesforce"
    if key and key not in load_full_config().get("profiles", {}):
        return key, None, (f"the connection this demo was built with ({key}) no longer exists — "
                           "nothing was deleted there")
    return key, load_config(key, connection_type=conn_type), None


def _delete_remote_assets(cp):
    """Delete what a build created in Tableau Cloud and/or the Salesforce org, from its checkpoint.

    Only assets the checkpoint tracks are touched: Pulse definitions and project; dashboards,
    vizzes, SDMs and workspaces; data streams this build created (with their DLOs); and CRM
    Accounts whose external IDs are scoped to this demo.
    """
    import aio_http as req
    results = []
    build_type = cp.get("build_type", "")
    has_pulse = (build_type == "pulse" or cp.get("pulse_def_ids") or cp.get("pulse_project_id")
                 or cp.get("pulse_group_id"))
    has_next = build_type == "next" or any(cp.get(k) for k in (
        "all_dash_apis", "all_viz_apis", "all_sdm_apis", "all_ws_apis", "all_stream_names"))

    if has_pulse:
        try:
            from connections import get_tableau_token
            key, config, err = _demo_connection(cp, "pulse")
            if err:
                raise RuntimeError(err)
            server, auth_token, site_id = get_tableau_token(config)
            base = server.server_address.rstrip("/")
            h_pulse = {"x-tableau-auth": auth_token, "Accept": "application/json", "Content-Type": "application/json"}

            for def_id in cp.get("pulse_def_ids", []):
                r = req.delete(f"{base}/api/-/pulse/definitions/{def_id}", headers=h_pulse, timeout=60)
                results.append(f"Pulse definition {def_id}: {'deleted' if r.ok else r.status_code}")

            if cp.get("pulse_project_id"):
                try:
                    server.projects.delete(cp["pulse_project_id"])
                    results.append(f"Project {cp.get('pulse_project_name', '')}: deleted")
                except Exception as e:
                    results.append(f"Project delete failed: {e}")

            # The group the build created for the metric subscriptions ("{Company} | {timestamp}").
            # By the ID in the checkpoint only: never by name, which could match someone else's group.
            if cp.get("pulse_group_id"):
                r = req.delete(f"{base}/api/{server.version or '3.24'}/sites/{site_id}/groups/{cp['pulse_group_id']}",
                               headers={"x-tableau-auth": auth_token}, timeout=60)
                gone = r.ok or r.status_code == 404
                results.append(f"Group {cp.get('pulse_group_name', cp['pulse_group_id'])}: "
                               f"{'deleted' if gone else r.status_code}")

            server.auth.sign_out()
        except Exception as e:
            results.append(f"Pulse cleanup error: {e}")

    if has_next:
        try:
            from connections import get_sf_token, sf_headers
            key, config, err = _demo_connection(cp, "next")
            if err:
                raise RuntimeError(err)
            sf_token, sf_instance = get_sf_token(config, profile_key=key)
            h = sf_headers(sf_token)

            def _delete(label, url):
                r = req.delete(url, headers=h, timeout=60)
                results.append(f"{label}: {'deleted' if r.ok else r.status_code}")

            for dash in cp.get("all_dash_apis", []):
                _delete(f"Dashboard {dash}", f"{sf_instance}/services/data/v66.0/tableau/dashboards/{dash}?minorVersion=12")
            for viz in cp.get("all_viz_apis", []):
                _delete(f"Viz {viz}", f"{sf_instance}/services/data/v66.0/tableau/visualizations/{viz}?minorVersion=12")
            for sdm in cp.get("all_sdm_apis", []):
                _delete(f"SDM {sdm}", f"{sf_instance}/services/data/v65.0/ssot/semantic/models/{sdm}")
            for ws in cp.get("all_ws_apis", []):
                _delete(f"Workspace {ws}", f"{sf_instance}/services/data/v65.0/tableau/workspaces/{ws}")

            # Streams this build created (never ones it only found), after the SDMs on them are gone
            for stream in dict.fromkeys(cp.get("all_stream_names", [])):
                _delete(f"Data stream {stream}",
                        f"{sf_instance}/services/data/v62.0/ssot/data-streams/{stream}?shouldDeleteDataLakeObject=true")

            account_ids = list((cp.get("crm_account_ids") or {}).values())
            if account_ids and cp.get("crm_ids_scoped"):
                from crm_upserter import delete_records_by_id
                deleted, failed = delete_records_by_id(sf_token, sf_instance, account_ids)
                results.append(f"CRM Accounts: {deleted} deleted" + (f", {failed} failed" if failed else ""))
            elif account_ids:
                # Built before Account IDs were scoped per demo: another demo may share these records
                results.append(f"CRM Accounts: {len(account_ids)} left in place "
                               "(this demo's Account IDs may be shared with other demos in the org)")
        except Exception as e:
            results.append(f"Next cleanup error: {e}")

    return results


@app.route("/api/demos/<slug>/open")
def open_demo_folder(slug):
    """Open a demo folder in Finder/Explorer."""
    import subprocess, platform as plat
    demos_dir = PROJECT_ROOT / "demos" / slug
    if not demos_dir.exists():
        return jsonify({"ok": False, "error": "Demo folder not found"})
    try:
        if plat.system() == "Darwin":
            subprocess.Popen(["open", str(demos_dir)])
        elif plat.system() == "Windows":
            subprocess.Popen(["explorer", str(demos_dir)])
        else:
            subprocess.Popen(["xdg-open", str(demos_dir)])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


def _roadmap_fallback() -> list:
    """ROADMAP.md Top Priorities, shown until the vote counts load (or if the org is unreachable)."""
    try:
        from roadmap_votes import parse_priorities
        return parse_priorities()
    except Exception:
        return []


@app.route("/api/roadmap")
def roadmap_items():
    from roadmap_votes import list_items, RoadmapError
    try:
        return jsonify({"ok": True, "items": list_items()})
    except RoadmapError as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/roadmap/picks", methods=["POST"])
def roadmap_picks():
    from roadmap_votes import set_picks, RoadmapError
    item_ids = (request.get_json(silent=True) or {}).get("itemIds", [])
    if not isinstance(item_ids, list):
        return jsonify({"ok": False, "error": "itemIds must be a list"})
    try:
        return jsonify({"ok": True, "items": set_picks(item_ids)})
    except RoadmapError as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/roadmap/suggest", methods=["POST"])
def roadmap_suggest():
    from roadmap_votes import suggest, RoadmapError
    data = request.get_json(silent=True) or {}
    try:
        return jsonify({"ok": True, **suggest(data.get("title", ""), data.get("summary", ""))})
    except RoadmapError as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/stats")
def get_stats():
    """Aggregate stats across all demos for the home page stats strip."""
    demos_dir = PROJECT_ROOT / "demos"
    total_demos = 0
    total_metrics = 0
    total_dashboards = 0
    total_vizzes = 0
    total_rows = 0

    if demos_dir.exists():
        for d in demos_dir.iterdir():
            if not d.is_dir() or d.name.startswith("."):
                continue
            cp_files = list(d.glob("*_checkpoint.json"))
            if cp_files:
                try:
                    cp = json.loads(cp_files[0].read_text())
                    total_demos += 1
                    total_metrics += len(cp.get("metric_apis", []) or cp.get("pulse_metric_ids", []))
                    total_dashboards += 1 if cp.get("dash_api") or cp.get("dash_done") else 0
                    total_vizzes += len([v for v in (cp.get("viz_apis", []) or cp.get("all_viz_apis", [])) if v])
                except Exception:
                    pass
            csv_files = list(d.glob("*.csv"))
            for cf in csv_files[:1]:
                try:
                    with open(str(cf)) as f:
                        total_rows += sum(1 for _ in f) - 1
                except Exception:
                    pass

    return jsonify({
        "demos": total_demos,
        "metrics": total_metrics,
        "dashboards": total_dashboards,
        "vizzes": total_vizzes,
        "rows": total_rows,
    })


@app.route("/api/demos/<slug>/build-log")
def view_build_log(slug):
    """Return the build log as plain text."""
    log_path = PROJECT_ROOT / "demos" / slug / f"{slug}_build.log"
    if not log_path.exists():
        return "No build log found for this demo.", 404
    return Response(log_path.read_text(), mimetype="text/plain")


@app.route("/api/demos/<slug>/walkthrough/<filename>")
def open_walkthrough(slug, filename):
    """Open a walkthrough file with the system default application."""
    import subprocess, platform as plat
    demos_dir = PROJECT_ROOT / "demos" / slug
    filepath = demos_dir / filename
    if not filepath.exists() or not (filename.endswith(".html") or filename.endswith(".docx")):
        return jsonify({"ok": False, "error": "File not found"}), 404
    try:
        if plat.system() == "Darwin":
            subprocess.Popen(["open", str(filepath)])
        elif plat.system() == "Windows":
            subprocess.Popen(["start", "", str(filepath)], shell=True)
        else:
            subprocess.Popen(["xdg-open", str(filepath)])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


# ---------------------------------------------------------------------------
# Routes — API
# ---------------------------------------------------------------------------

@app.route("/api/test-tableau", methods=["POST"])
def test_tableau():
    """Test Tableau Cloud connection and return live site details."""
    try:
        from connections import get_tableau_token, tableau_headers, load_config
        import aio_http as req
        profile_key = (request.get_json(silent=True) or {}).get("profile_key")
        config = load_config(profile_key)
        tc = config["tableau"]
        server, token, site_id = get_tableau_token(config)
        base = tc["server_url"].rstrip("/")
        h = tableau_headers(token)

        pulse_ok = False
        pulse_count = 0
        try:
            r = req.get(f"{base}/api/-/pulse/definitions?page_size=1", headers=h)
            pulse_ok = r.status_code == 200
            if pulse_ok:
                pulse_count = r.json().get("total_count", 0)
        except Exception:
            pass

        ds_count = 0
        try:
            _, page = server.datasources.get()   # one page; the total is the whole site (it capped at 100)
            ds_count = page.total_available or 0
        except Exception:
            pass

        project_count = 0
        try:
            _, page = server.projects.get()
            project_count = page.total_available or 0
        except Exception:
            pass

        wb_count = 0
        try:
            _, page = server.workbooks.get()
            wb_count = page.total_available or 0
        except Exception:
            pass

        server.auth.sign_out()
        return jsonify({
            "ok": True,
            "site_id": site_id,
            "site_name": tc.get("site_name", ""),
            "server_url": tc.get("server_url", ""),
            "pulse_api": pulse_ok,
            "pulse_definitions": pulse_count,
            "datasources": ds_count,
            "workbooks": wb_count,
            "projects": project_count,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/test-salesforce", methods=["POST"])
def test_salesforce():
    """Test Salesforce + Data Cloud connections and return live org details."""
    try:
        from connections import get_sf_token, get_dc_token, sf_headers as sfh, load_config
        import aio_http as req
        profile_key = (request.get_json(silent=True) or {}).get("profile_key")
        config = load_config(profile_key)
        sf_token, sf_instance = get_sf_token(config)
        h = sfh(sf_token)

        identity = {}
        try:
            r = req.get(f"{sf_instance}/services/oauth2/userinfo",
                        headers={"Authorization": f"Bearer {sf_token}"})
            if r.ok:
                ui = r.json()
                identity["username"] = ui.get("preferred_username", "")
                identity["org_id"] = ui.get("organization_id", "")
                identity["display_name"] = ui.get("name", "")
        except Exception:
            pass

        dc_ok = False
        dc_domain = ""
        try:
            dc_token, dc_domain = get_dc_token(sf_token, sf_instance)
            dc_ok = True
        except Exception:
            pass

        workspaces = []
        try:
            r = req.get(f"{sf_instance}/services/data/v65.0/tableau/workspaces", headers=h)
            if r.ok:
                workspaces = [{"name": w.get("label", w.get("name", "")),
                               "api": w.get("name", "")}
                              for w in r.json().get("workspaces", [])]
        except Exception:
            pass

        sdm_count = 0
        try:
            r = req.get(f"{sf_instance}/services/data/v65.0/ssot/semantic/models", headers=h)
            if r.ok:
                sdm_count = len(r.json().get("items", []))
        except Exception:
            pass

        connector_name = config.get("salesforce", {}).get("ingestion_connector_name", "")
        connector_ok = False
        try:
            r = req.get(f"{sf_instance}/services/data/v62.0/ssot/connections",
                        headers=h, params={"connectorType": "IngestApi", "limit": 100})
            if r.ok:
                for c in r.json().get("connections", []):
                    if connector_name and connector_name in c.get("name", ""):
                        connector_ok = True
                        break
        except Exception:
            pass

        mcp_ok = False
        mcp_error = ""
        try:
            from mcp_client import MCPClient
            mcp = MCPClient(config)
            mcp_error = f"available={mcp.available}, client_id={bool(mcp.mcp_client_id)}, refresh={bool(mcp.sf.get('mcp_refresh_token'))}"
            if mcp.available:
                mcp.authenticate()
                mcp_ok = True
                mcp_error = ""
            else:
                mcp_error = f"No mcp_client_id in profile. Keys: {list(config.get('salesforce', {}).keys())[:8]}"
        except Exception as e:
            mcp_error = f"Auth failed: {str(e)[:200]}"

        return jsonify({
            "ok": True,
            "instance": sf_instance,
            "username": identity.get("username", ""),
            "display_name": identity.get("display_name", ""),
            "org_id": identity.get("org_id", ""),
            "data_cloud": dc_ok,
            "dc_domain": dc_domain,
            "workspaces": workspaces,
            "sdm_count": sdm_count,
            "connector_ok": connector_ok,
            "connector_name": connector_name,
            "mcp_ok": mcp_ok,
            "mcp_error": mcp_error,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


JOB_THREAD_PREFIX = "aio-job:"


def _start_job(label, target):
    """Run a background job on a named thread, so a restart can tell the user what it would stop."""
    t = threading.Thread(target=target, daemon=True, name=JOB_THREAD_PREFIX + label)
    t.start()
    return t


def _prune_jobs(jobs: dict, keep: int = 30):
    """Forget the oldest finished jobs so the job tables don't grow for the life of the server."""
    done = [k for k, j in jobs.items() if j.get("state") != "running"]
    for k in done[:max(0, len(done) - keep)]:
        jobs.pop(k, None)


def _running_jobs() -> list:
    return [t.name[len(JOB_THREAD_PREFIX):] for t in threading.enumerate()
            if t.name.startswith(JOB_THREAD_PREFIX) and t.is_alive()]


def _schedule_restart(delay=1.5):
    """Restart the server after the response is sent, so code changes on disk are loaded.

    A separate helper (restart_helper.py) waits for this process to exit and the port to free up,
    then starts a fresh server, writing everything to aio_launcher.log. Re-exec'ing in place
    sometimes left nothing running and nothing in the log. The page waits for /api/version."""
    def _restart():
        port = int(os.environ.get("AIO_PORT", 5100))
        log = open(PROJECT_ROOT / "aio_launcher.log", "a")
        env = dict(os.environ, AIO_RESTARTED="1", PYTHONUNBUFFERED="1")   # no new browser tab; log lines land now
        subprocess.Popen([sys.executable, str(Path(__file__).parent / "restart_helper.py"),
                          str(os.getpid()), str(port), sys.executable, *sys.argv],
                         cwd=os.getcwd(), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         start_new_session=True, close_fds=True)
        os._exit(0)
    threading.Timer(delay, _restart).start()


@app.route("/api/restart", methods=["POST"])
def restart_server():
    """Restart the server (sidebar restart button) so code changes on disk are loaded.
    A restart stops running jobs, so it asks first unless the page sends force."""
    jobs = _running_jobs()
    if jobs and not (request.get_json(silent=True) or {}).get("force"):
        return jsonify({"ok": False, "busy": jobs})
    _schedule_restart()
    return jsonify({"ok": True, "message": "Restarting"})


@app.route("/api/switch-profile", methods=["POST"])
@_config_txn
def switch_profile():
    """Switch the active connection. Supports per-type switching via conn_type."""
    try:
        from connections import load_full_config, set_active_profile, set_active_connection
        data = request.get_json(silent=True)
        key = data.get("key")
        conn_type = data.get("conn_type")
        if not key:
            return jsonify({"ok": False, "error": "No connection key provided"})
        full = load_full_config()
        if key not in full.get("profiles", {}):
            return jsonify({"ok": False, "error": f"Connection '{key}' not found"})
        if conn_type in ("salesforce", "tableau_cloud"):
            set_active_connection(full, conn_type, key)
        else:
            set_active_profile(full, key)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/version", methods=["GET"])
def version_check():
    """Compare local version against remote origin/main."""
    import subprocess
    local_version = ""
    version_path = PROJECT_ROOT / "VERSION"
    if version_path.exists():
        local_version = version_path.read_text().strip()

    remote_version = local_version
    behind = False
    try:
        subprocess.run(["git", "fetch", "origin", "main", "--quiet"],
                       cwd=str(PROJECT_ROOT), capture_output=True, timeout=10)
        result = subprocess.run(
            ["git", "show", "origin/main:VERSION"],
            cwd=str(PROJECT_ROOT), capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0:
            remote_version = result.stdout.strip()

        rev_list = subprocess.run(
            ["git", "rev-list", "--count", "HEAD..origin/main"],
            cwd=str(PROJECT_ROOT), capture_output=True, text=True, timeout=5,
        )
        if rev_list.returncode == 0:
            behind = int(rev_list.stdout.strip()) > 0
    except Exception:
        pass

    return jsonify({
        "local": local_version,
        "remote": remote_version,
        "behind": behind,
        # only when GitHub has commits this copy doesn't: a copy that's ahead (unpushed work) has a
        # different VERSION too, and offering it GitHub's older version as an "update" would be wrong
        "update_available": behind,
    })


@app.route("/api/update", methods=["POST"])
def update():
    """Reset to origin/main (same strategy as /update CLI skill). Protects config.json and demos/.
    Installs the incoming version's new dependencies first (pip failure = no update), then restarts
    the server so the new code and packages are loaded."""
    import subprocess
    import tempfile
    import time
    run = lambda cmd: subprocess.run(cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True, timeout=30)
    try:
        run(["git", "fetch", "origin", "main", "--quiet"])
        rev_before = run(["git", "rev-parse", "HEAD"]).stdout.strip()
        rev_remote = run(["git", "rev-parse", "origin/main"]).stdout.strip()
        backup_note = ""
        if rev_before != rev_remote:
            if run(["git", "merge-base", "--is-ancestor", rev_remote, rev_before]).returncode == 0:
                # Only ahead: unpushed local commits and nothing new upstream. A reset would delete them.
                return jsonify({"ok": True, "updated": False,
                                "output": "Already up to date. This copy also has commits that aren't on GitHub yet."})
            if run(["git", "merge-base", "--is-ancestor", rev_before, rev_remote]).returncode != 0:
                # Diverged: keep the local commits on a branch before matching GitHub
                branch = "backup/pre-update-" + time.strftime("%Y%m%d-%H%M%S")
                if run(["git", "branch", branch, rev_before]).returncode == 0:
                    backup_note = f"\nYour local commits were saved to branch {branch}."
        deps_note = ""
        incoming = run(["git", "show", "origin/main:requirements.txt"])
        if incoming.returncode == 0 and rev_before != run(["git", "rev-parse", "origin/main"]).stdout.strip():
            import deps
            with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as tf:
                tf.write(incoming.stdout)
            try:
                res = deps.sync(path=tf.name, log=lambda m: None)
            finally:
                os.unlink(tf.name)
            if not res["ok"]:
                return jsonify({"ok": False, "updated": False,
                                "output": "Couldn't install the update's new dependencies, so the update wasn't "
                                          "applied: " + res["output"]})
            deps_note = res["output"] if res["installed"] else ""
        # config.json and the user's demos are gitignored, so the reset leaves them alone
        result = run(["git", "reset", "--hard", "origin/main"])
        rev_after = run(["git", "rev-parse", "HEAD"]).stdout.strip()
        updated = rev_before != rev_after
        output = result.stdout.strip() or result.stderr.strip()
        if updated:
            log = run(["git", "log", "--oneline", f"{rev_before[:8]}..HEAD"])
            output += "\n" + log.stdout.strip() + ("\n" + deps_note if deps_note else "") + backup_note

            jobs = _running_jobs()
            if jobs:
                # Restarting would stop them: the update is applied, the restart waits for the user
                return jsonify({"ok": True, "updated": True, "output": output, "restart_deferred": jobs})
            _schedule_restart()
        return jsonify({"ok": True, "updated": updated, "output": output})
    except Exception as e:
        return jsonify({"ok": False, "updated": False, "output": str(e)})


@app.route("/api/setup/create-profile", methods=["POST"])
@_config_txn
def create_profile():
    """Create a new connection profile (or switch to existing) with the given label."""
    try:
        from connections import load_full_config, save_profile, set_active_profile, make_profile_key, get_profile
        data = request.get_json(silent=True) or {}
        label = data.get("label", "").strip()
        if not label:
            return jsonify({"ok": False, "error": "Profile name is required"})

        full = load_full_config()
        key = make_profile_key(label)

        if key in full.get("profiles", {}):
            set_active_profile(full, key)
            return jsonify({"ok": True, "key": key, "existing": True})

        import copy
        from connections import _EMPTY_PROFILE
        profile = copy.deepcopy(_EMPTY_PROFILE)
        profile["label"] = label
        save_profile(full, key, profile)
        set_active_profile(full, key)
        return jsonify({"ok": True, "key": key, "existing": False})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


def _auto_ctx():
    """Profile key + CLI alias for the automatic org setup routes."""
    from connections import load_full_config
    data = request.get_json(silent=True) or {}
    full = load_full_config()
    key = data.get("profile_key") or full.get("active_salesforce")
    if not key or key not in full.get("profiles", {}):
        raise RuntimeError("No active connection. Create one in Step 1 first.")
    return data, full, key, "aio-" + key.replace("_", "-")


@app.route("/api/setup/auto/login", methods=["POST"])
def auto_setup_login():
    """Automatic setup 1/4: Salesforce CLI preflight + browser login (no app needed)."""
    try:
        import org_bootstrap as ob
        ok, msg = ob.preflight()
        if not ok:
            return jsonify({"ok": False, "error": msg, "no_cli": True})
        data, _, _, alias = _auto_ctx()
        return jsonify({"ok": True, **ob.cli_login(alias, bool(data.get("sandbox")))})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/setup/auto/apps", methods=["POST"])
def auto_setup_apps():
    """Automatic setup 2/4: deploy or reuse AIO's External Client Apps."""
    try:
        import org_bootstrap as ob
        data, _, _, alias = _auto_ctx()
        include_mcp = bool(data.get("include_mcp", True))
        apps = ob.deploy_apps(alias, include_mcp=include_mcp, update_existing=bool(data.get("update_existing")))
        needs_update = any(v["status"] == "needs_update" for v in apps.values())
        servers = ob.ensure_mcp_servers(alias) if include_mcp and not needs_update else {}
        return jsonify({"ok": True, "apps": apps, "needs_update": needs_update, "mcp_servers": servers})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/setup/auto/wait", methods=["POST"])
def auto_setup_wait():
    """Automatic setup 3/4: block until the new apps are live on every login server."""
    try:
        import org_bootstrap as ob
        data, _, _, alias = _auto_ctx()
        secs = ob.wait_until_active(ob.org_info(alias)["instance_url"], data.get("keys", []))
        return jsonify({"ok": True, "seconds": secs})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/setup/auto/authorize", methods=["POST"])
def auto_setup_authorize():
    """Automatic setup 4/4: AIO browser login, Data Cloud check, Ingest connector, profile save."""
    try:
        import org_bootstrap as ob
        data, full, key, alias = _auto_ctx()
        saved = ob.authorize_and_save(key, ob.org_info(alias)["instance_url"], data["rest_key"],
                                      data.get("mcp_key", ""), full["profiles"][key].get("label"), alias)
        return jsonify({"ok": True, **saved})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/setup/auto/features", methods=["POST"])
def auto_setup_features():
    """Automatic setup, last step: turn on the Tableau Next features AIO's demos use (Setup > Tableau Next Features)."""
    try:
        import org_bootstrap as ob
        _, _, _, alias = _auto_ctx()
        return jsonify({"ok": True, "features": ob.ensure_tableau_features(alias)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/oauth/mcp", methods=["POST"])
def oauth_mcp():
    """Run OAuth flow specifically for the MCP ECA to get an MCP refresh token."""
    try:
        from connections import load_full_config, save_full_config
        data = request.get_json(silent=True) or {}
        full = load_full_config()
        key = data.get("profile_key") or full.get("active_salesforce")
        if not key or key not in full.get("profiles", {}):
            return jsonify({"ok": False, "error": "No active profile."})

        sf = full["profiles"][key].get("salesforce", {})
        mcp_client_id = sf.get("mcp_client_id", "")
        mcp_client_secret = sf.get("mcp_client_secret", "")
        sf_login_url = sf.get("sf_login_url", "https://login.salesforce.com")

        if not mcp_client_id:
            return jsonify({"ok": False, "error": "No MCP Consumer Key configured."})

        from oauth_flow import get_refresh_token
        tokens = get_refresh_token(mcp_client_id, mcp_client_secret, sf_login_url,
                                   scopes="mcp_api refresh_token")

        from connections import config_lock
        with config_lock():
            full = load_full_config()   # fresh: the login above can take a minute
            if key not in full.get("profiles", {}):
                return jsonify({"ok": False, "error": "That connection was removed during sign-in."})
            sf_cfg = full["profiles"][key].setdefault("salesforce", {})
            sf_cfg["mcp_refresh_token"] = tokens["refresh_token"]
            if tokens.get("code_verifier"):
                sf_cfg["mcp_code_verifier"] = tokens["code_verifier"]
            from connections import pin_login_url
            pin_login_url(sf_cfg, tokens.get("instance_url", ""))   # next login can't go cross-org
            full["profiles"][key].pop("_token_cache", None)
            if tokens.get("access_token"):   # used as is by the next MCP call: no refresh right after a login
                from mcp_client import cache_access
                cache_access(full["profiles"][key], tokens["access_token"])
            save_full_config(full)

        return jsonify({"ok": True, "instance_url": tokens.get("instance_url", "")})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/oauth/start", methods=["POST"])
def oauth_start():
    """Run the Salesforce OAuth browser flow and save the refresh token."""
    try:
        from connections import load_full_config, save_full_config

        data = request.get_json(silent=True) or {}
        full = load_full_config()
        key = data.get("profile_key") or full.get("active_salesforce")
        if not key or key not in full.get("profiles", {}):
            return jsonify({"ok": False, "error": "No active profile. Run Setup first."})

        sf = full["profiles"][key].get("salesforce", {})
        client_id = sf.get("client_id", "")
        client_secret = sf.get("client_secret", "")
        sf_login_url = sf.get("sf_login_url", "https://login.salesforce.com")

        if not client_id:
            return jsonify({"ok": False,
                            "error": "No Client ID configured. Fill in the Client ID in Step 2 first."})

        from oauth_flow import get_refresh_token
        tokens = get_refresh_token(client_id, client_secret, sf_login_url)

        from connections import config_lock
        with config_lock():
            full = load_full_config()   # fresh: the login above can take a minute
            if key not in full.get("profiles", {}):
                return jsonify({"ok": False, "error": "That connection was removed during sign-in."})
            sf_cfg = full["profiles"][key].setdefault("salesforce", {})
            sf_cfg["refresh_token"] = tokens["refresh_token"]
            if tokens.get("code_verifier"):
                sf_cfg["code_verifier"] = tokens["code_verifier"]
            sf_cfg.pop("pkce_refresh_mode", None)
            from connections import pin_login_url
            pin_login_url(sf_cfg, tokens.get("instance_url", ""))   # next login can't go cross-org
            full["profiles"][key].pop("_token_cache", None)
            save_full_config(full)

        return jsonify({
            "ok": True,
            "instance_url": tokens.get("instance_url", ""),
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/save-config", methods=["POST"])
@_config_txn
def save_config():
    """Save config.json — updates the active profile within the full config structure."""
    try:
        from connections import load_full_config, save_full_config
        data = request.get_json(silent=True)
        full = load_full_config()

        # Anthropic API key is global (not per-profile) — save it even without a profile
        if "anthropic" in data:
            from claude_credentials import is_subscription_token, SUBSCRIPTION_TOKEN_MSG
            if is_subscription_token((data["anthropic"] or {}).get("api_key")):
                return jsonify({"ok": False, "error": SUBSCRIPTION_TOKEN_MSG})
            full.setdefault("anthropic", {}).update(data["anthropic"])

        key = full.get("active_salesforce")
        if key and key in full.get("profiles", {}):
            profile = full["profiles"][key]
            if "tableau" in data:
                profile.setdefault("tableau", {}).update(data["tableau"])
            if "salesforce" in data:
                profile.setdefault("salesforce", {}).update(data["salesforce"])
            full["profiles"][key] = profile
        elif "tableau" in data or "salesforce" in data:
            return jsonify({"ok": False, "error": "No active profile found. Create a connection in Setup first."})

        save_full_config(full)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/profiles/list", methods=["GET"])
def profiles_list():
    """Return connections with org details for the build destination picker."""
    from connections import load_full_config
    full = load_full_config()
    active_sf = full.get("active_salesforce")
    active_tc = full.get("active_tableau_cloud")
    result = []
    for key, p in full.get("profiles", {}).items():
        tc = p.get("tableau", {})
        sf = p.get("salesforce", {})
        entry = {
            "key": key,
            "label": p.get("label", key),
            "active": key == active_sf or key == active_tc,
            "active_salesforce": key == active_sf,
            "active_tableau_cloud": key == active_tc,
            "has_tableau": bool(tc.get("pat_secret") and tc.get("site_name")),
            "has_salesforce": bool(sf.get("refresh_token") and sf.get("client_id")),
            "tableau_site": tc.get("site_name", ""),
            "tableau_server": tc.get("server_url", ""),
            "sf_login_url": sf.get("sf_login_url", ""),
            "dc_domain": sf.get("data_cloud_domain", ""),
        }
        result.append(entry)
    return jsonify(result)


@app.route("/api/close-loop/search-record", methods=["POST"])
def close_loop_search_record():
    """Search for a CRM record by name or ID for golden record selection."""
    try:
        from connections import load_config, get_sf_token
        from close_loop import search_golden_record
        data = request.get_json(silent=True) or {}
        record_type = data.get("record_type", "Account")
        search = data.get("search", "")
        config = load_config(connection_type="salesforce")
        sf_token, sf_instance = get_sf_token(config)
        h = {"Authorization": f"Bearer {sf_token}", "Content-Type": "application/json"}
        records = search_golden_record(sf_instance, h, record_type, search)
        return jsonify({"ok": True, "records": records})
    except Exception as e:
        return jsonify({"ok": False, "records": [], "error": str(e)})


@app.route("/api/close-loop/deploy", methods=["POST"])
def close_loop_deploy():
    """Deploy close-the-loop Flows for a demo."""
    try:
        data = request.get_json(silent=True) or {}
        slug = data.get("slug", "")
        action = data.get("action", "task")
        trigger = data.get("trigger", "slack_button")
        notify = data.get("notify", "chatter")
        golden_record = data.get("golden_record")

        if not slug:
            return jsonify({"ok": False, "error": "No slug provided"})
        if not _safe_name(slug):
            return jsonify({"ok": False, "error": "Invalid demo name"}), 400

        # Save golden record to checkpoint BEFORE running build so cmd_plan reads it
        import json as _json
        cp_path = PROJECT_ROOT / "demos" / slug / f"{slug}_checkpoint.json"
        if golden_record and cp_path.exists():
            cp = _json.loads(cp_path.read_text())
            cp["golden_record"] = golden_record
            cp_path.write_text(_json.dumps(cp, indent=2, default=str))

        import subprocess
        cmd = [sys.executable, str(PROJECT_ROOT / "close_loop.py"), "build",
               "--slug", slug, "--action", action, "--trigger", trigger, "--notify", notify]
        result = subprocess.run(cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True, timeout=120)

        if result.returncode == 0:
            flow_names = [line.strip() for line in result.stdout.split("\n")
                          if "AiO_" in line and ("Flow" in line or "deployed" in line.lower())]
            return jsonify({"ok": True, "flows": flow_names, "output": result.stdout[-500:]})
        else:
            return jsonify({"ok": False, "error": result.stderr[-500:] or result.stdout[-500:]})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/demos/list", methods=["GET"])
def demos_list_api():
    """Return list of existing demos with metadata for the build page picker."""
    demos_dir = PROJECT_ROOT / "demos"
    result = []
    if demos_dir.exists():
        for d in sorted(demos_dir.iterdir()):
            if not d.is_dir() or d.name.startswith("."):
                continue
            csv_files = sorted(d.glob("*.csv"))
            if not csv_files:
                continue
            info = {"slug": d.name, "company": d.name.replace("_", " ").title()}
            cp_file = d / f"{d.name}_checkpoint.json"
            if cp_file.exists():
                try:
                    cp = json.loads(cp_file.read_text())
                    info["company"] = cp.get("company", info["company"])
                    info["build_type"] = cp.get("build_type", "")
                except (json.JSONDecodeError, KeyError):
                    pass
            try:
                import pandas as _pd
                df = _pd.read_csv(str(csv_files[-1]), nrows=1)
                info["columns"] = list(df.columns)
            except Exception:
                info["columns"] = []
            result.append(info)
    return jsonify(result)


@app.route("/api/demos/<slug>/rebuild", methods=["GET"])
def demo_rebuild_config(slug):
    """The saved story and Build page inputs of a built demo, for an exact rebuild (Existing Demo → Use)."""
    if not re.fullmatch(r"[a-z0-9_]{1,120}", slug or ""):
        return jsonify({"ok": False, "error": "Unknown demo"}), 404
    from builder import rebuild_config
    try:
        cfg = rebuild_config(slug)
    except (OSError, json.JSONDecodeError) as e:
        return jsonify({"ok": False, "error": f"Couldn't read the demo's checkpoint: {e}"})
    if not cfg:
        return jsonify({"ok": False, "error": "This demo has no saved story (it was built before AIO kept one), "
                                              "so the story is generated again."})
    return jsonify({"ok": True, **cfg})


@app.route("/api/build/upload", methods=["POST"])
def build_upload():
    """Extract text from uploaded files (PDF, DOCX, PPTX, TXT, CSV, images). Optional form field
    max_chars (default 15000, up to 100000) — the Update Rev Intel page sends more for long BRDs."""
    if "file" not in request.files:
        return jsonify({"ok": False, "error": "No file provided"})
    f = request.files["file"]
    if not f.filename:
        return jsonify({"ok": False, "error": "Empty filename"})

    fname = f.filename.lower()
    try:
        limit = max(1000, min(int(request.form.get("max_chars", 15000)), 100000))
    except ValueError:
        limit = 15000
    try:
        if fname.endswith(".txt") or fname.endswith(".md"):
            text = f.read().decode("utf-8", errors="replace")
        elif fname.endswith(".csv"):
            text = f.read().decode("utf-8", errors="replace")
            lines = text.strip().split("\n")
            if len(lines) > 50:
                text = "\n".join(lines[:50]) + f"\n... ({len(lines)} total rows)"
        elif fname.endswith(".pdf"):
            try:
                import pypdf as _pdf   # cleaner text than PyPDF2 (keeps words on one line)
            except ImportError:
                import PyPDF2 as _pdf
            reader = _pdf.PdfReader(f)
            pages = []
            for page in reader.pages[:60]:
                pages.append(page.extract_text() or "")
            import re as _re
            text = _re.sub(r"[^\S\n]{2,}", " ", "\n".join(pages))   # collapse padded word gaps
        elif fname.endswith(".docx"):
            import docx
            doc = docx.Document(f)
            text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
            for t in doc.tables:   # BRD requirements usually live in tables
                rows = [" | ".join(c.text.strip() for c in r.cells) for r in t.rows]
                text += "\n\n" + "\n".join(r for r in rows if r.strip(" |"))
        elif fname.endswith(".pptx"):
            import io, zipfile, re as _re, html as _html
            z = zipfile.ZipFile(io.BytesIO(f.read()))
            slides = sorted((n for n in z.namelist() if _re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                            key=lambda n: int(_re.search(r"(\d+)\.xml$", n).group(1)))
            parts = []
            for i, n in enumerate(slides, 1):
                xml = z.read(n).decode("utf-8", errors="replace")
                paras = ["".join(_re.findall(r"<a:t[^>]*>([^<]*)</a:t>", para))
                         for para in _re.findall(r"<a:p[ >].*?</a:p>", xml, _re.S)]
                body = "\n".join(_html.unescape(x) for x in paras if x.strip())
                if body:
                    parts.append(f"[Slide {i}]\n{body}")
            text = "\n\n".join(parts)
        elif fname.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
            import base64
            data = f.read()
            b64 = base64.b64encode(data).decode("ascii")
            ext = fname.rsplit(".", 1)[-1]
            mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                    "gif": "image/gif", "webp": "image/webp"}.get(ext, "image/png")
            return jsonify({"ok": True, "filename": f.filename, "type": "image",
                            "data_url": f"data:{mime};base64,{b64}"})
        else:
            text = f.read().decode("utf-8", errors="replace")

        if len(text) > limit:
            text = text[:limit] + "\n... (truncated)"

        return jsonify({"ok": True, "filename": f.filename, "type": "text", "text": text})
    except Exception as e:
        return jsonify({"ok": False, "error": f"Failed to read {f.filename}: {str(e)[:200]}"})


@app.route("/api/build/generate-story", methods=["POST"])
def build_generate_story():
    """Use Claude API to generate story + metrics from user inputs."""
    data = request.get_json(silent=True) or {}
    try:
        from builder import generate_story
        result = generate_story(
            company=data.get("company", ""),
            industry=data.get("industry", ""),
            use_case=data.get("use_case", ""),
            audience=data.get("audience", ""),
            notes=data.get("notes", ""),
            research_depth=data.get("research_depth", "quick"),
            dashboard_template=data.get("dashboard_template", "z_layout"),
        )
        if not result.get("metric_config"):
            return jsonify({"ok": False, "error": "AI returned a response but no metrics were generated. Try again with more detail about the use case."})
        return jsonify({"ok": True, **result})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"ok": False, "error": str(e)[:500]})


def _build_data_app_options(raw):
    """The Build page's data app choices, checked: which platforms, the look (the SE's answers to Claude's design
    questions + free text, as one brief) and the customer branding. None when the box isn't ticked."""
    from dataapps import common as DA
    raw = raw if isinstance(raw, dict) else {}
    platforms = [p for p in raw.get("platforms") or [] if p in ("next", "cloud")]
    if not platforms:
        return None
    look = (raw.get("look") or "").strip()[:2000]
    ask = "\n\n".join(x for x in (DA.design_brief(raw.get("design")), look and "The SE's notes on the look:\n" + look) if x)
    website = re.sub(r"\s+", "", str(raw.get("website") or ""))[:300]
    return {"platforms": platforms, "ask": ask[:6000], "brand": bool(raw.get("brand")), "website": website}


@app.route("/api/build/start", methods=["POST"])
def build_start():
    """Kick off a real demo build in a background thread."""
    import re as _re
    data = request.get_json(silent=True) or {}
    company = data.get("company", "Demo")
    build_id = _re.sub(r"[^a-z0-9]+", "_", company.lower()).strip("_") or "demo"

    existing = progress_queues.get(build_id)
    if existing and existing.running():
        # Already building this one (double click, or a reload mid-build): show that build's
        # progress, replayed from the start, instead of starting a second one over the same folder
        # Say so: the settings in this request (a Data App ticked since, say) don't reach the running build
        # (2026-12-07: a second Build click with Data App ticked was silently attached to the first build)
        return jsonify({"ok": True, "build_id": build_id, "already_running": True,
                        "note": "This demo is already building, so this shows that build. Changes made since it "
                                "started (outputs, Data App, branding) don't apply to it: build again when it finishes."})
    channel = progress_queues[build_id] = ProgressChannel()
    _prune_channels(progress_queues)

    demo_name = data.get("demo_name", "") or company
    build_config = {
        "company": company,
        "demo_name": demo_name,
        "industry": data.get("industry", ""),
        "use_case": data.get("use_case", ""),
        "audience": data.get("audience", ""),
        "notes": data.get("notes", ""),
        "research_depth": data.get("research_depth", "quick"),
        "story_config": data.get("story_config", {}),
        "profile_key": data.get("profile_key"),
        "pulse_profile_key": data.get("pulse_profile_key"),
        "next_profile_key": data.get("next_profile_key"),
        "crma_profile_key": data.get("crma_profile_key"),
        "advanced": data.get("advanced", {}),
        "outputs": data.get("outputs", {"csv": True}),
        "dashboard_template": data.get("dashboard_template", "z_layout"),
        "dashboard_templates": data.get("dashboard_templates") or [],
        "brand": data.get("brand", {}),
        "data_app": _build_data_app_options(data.get("data_app")),
    }

    def _run():
        from builder import run_build
        try:
            run_build(build_id, build_config, channel)
        finally:
            if not channel.finished:   # the build died without reporting; release the page
                channel.put({"stage": "error", "message": "The build stopped unexpectedly — see the build log.", "pct": -1})

    channel.thread = _start_job(f"build {company}", _run)

    return jsonify({"ok": True, "build_id": build_id})


# ---------------------------------------------------------------------------
# Update Rev Intel (/update-rev-intel skill) — Q&A capture + revintel engine runner
# ---------------------------------------------------------------------------
REVINTEL_SAFE = {"inspect": [], "plan": [], "refresh-plan": ["refresh", "--plan"], "draft": ["draft"],
                 "roll-plan": ["roll"], "add-plan": ["add"], "account360-plan": ["account360", "--plan"],
                 "opty360-plan": ["opty360", "--plan"], "touches-plan": ["touches"], "cases-plan": ["cases"],
                 "ed-dataset": ["ed-dataset"], "ed-fields-plan": ["ed-fields"]}   # ed-dataset writes only local files
REVINTEL_BUILD_ALL = [["team", "people"], ["apply"], ["team", "reassign"], ["team", "quotas"], ["touches", "--apply"], ["refresh"]]
REVINTEL_MOVE_ALL = [["roll", "--apply"], ["add", "--apply"], ["touches", "--apply"], ["refresh"]]
REVINTEL_WRITES = {"team-people": ["team", "people"], "apply": ["apply"], "team-reassign": ["team", "reassign"],
                   "team-quotas": ["team", "quotas"], "refresh": ["refresh"], "roll": ["roll", "--apply"], "add": ["add", "--apply"],
                   "account360": ["account360"], "opty360": ["opty360"], "touches": ["touches", "--apply"],
                   "cases": ["cases", "--apply"], "ed-dataset-load": ["ed-dataset", "--load"],
                   "ed-fields": ["ed-fields", "--apply"], "ed-values": ["ed-fields", "--values", "--apply"],
                   "ed-refresh": ["ed-fields", "--refresh-counts", "--apply"]}


def _revintel_dir(slug):
    import re as _re
    if not _re.fullmatch(r"[a-z0-9_]{2,60}", slug or ""):
        raise ValueError("Demo folder name must be lowercase letters, numbers and underscores")
    return PROJECT_ROOT / "demos" / slug


# Sales Insights / Service Insights deploys share one page (insights_deploy.html) and one engine
# (salesinsights/deploy.py); each product has its own CLI module and checkpoint folder.
INSIGHTS = {
    "sales": {"module": "salesinsights", "dir": "sales_insights", "label": "Sales Insights", "route": "/deploy-sales-insights",
              "active": "sales_insights",
              "subtitle": "Deploy a standalone copy of Tableau Next Sales Insights to any org with Data Cloud: six dashboards, 68 vizzes and the semantic model behind them, on synthetic data dated relative to today. The org doesn't need the managed Sales Insights app or any CRM data.",
              "source_note": "never the Tableau Next &amp; Slack org (the source; the deploy refuses it)",
              "creates": ["One workspace, \"Sales Insights\", with six dashboards: Sales Performance, Team Performance, Leaderboard, Sales Stage Progression, Sales Stage Conversion, Lead Analysis",
                          "One semantic model (136 calculations, 9 parameters, 7 metrics, 17 joins) and 68 vizzes",
                          "15 <code>si_*</code> data streams on the connection's ingest connector"],
              "confirm": "Creates a \"Sales Insights\" workspace, a semantic model, 68 vizzes, 6 dashboards and 15 data streams.",
              "package": "salesinsights/package/sales_insights_package.json",
              "story": ["<strong>Team Harbor is behind:</strong> Rachel Kim's team wins ~29% of closed deals vs ~42–44% for Summit and Ridge, with smaller deals.",
                        "<strong>Pushes and stalls cluster on two Harbor reps,</strong> Lucas Moreau and Mateo Silva (Sales Stage Progression, Leaderboard).",
                        "<strong>Lead conversion</strong> runs from ~60% (Referral) to under 10% (Trade Show) (Lead Analysis).",
                        "<strong>Open deals with no activity</strong> fill the Leaderboard \"No Activity\" tab.",
                        "Sales leader: Morgan Reyes. Use the \"Team Member\" filter to drill from the leader to a manager's team. All names are fictional."],
              "refresh_note": "The data is dated to the day it's generated. If the deploy is more than a couple of weeks old, refresh it before a meeting: Remove, then Deploy."},
    "service": {"module": "serviceinsights", "dir": "service_insights", "label": "Service Insights", "route": "/deploy-service-insights",
                "active": "service_insights",
                "subtitle": "Deploy a standalone copy of Tableau Next Service Insights to any org with Data Cloud: the Cases, Omni-Channel and My Service Performance dashboards, 46 vizzes and the semantic model behind them, on a snapshot of a seeded service story. The org doesn't need Service Cloud, Omni-Channel, surveys or any CRM data.",
                "source_note": "not an org that already has Service Insights (the deploy refuses one)",
                "creates": ["One workspace, \"Service Insights\", with three dashboards: Cases, Omni-Channel, My Service Performance",
                            "One semantic model (95 calculations, 8 parameters, 29 metrics, 19 joins) and 46 vizzes",
                            "14 <code>svc_*</code> data streams on the connection's ingest connector (about 30k rows)"],
                "confirm": "Creates a \"Service Insights\" workspace, a semantic model, 46 vizzes, 3 dashboards and 14 data streams.",
                "package": "serviceinsights/package/service_insights_package.json",
                "story": ["<strong>CSAT is falling:</strong> about 4.5 to 4.2 over the last few months, and escalations are rising (Cases).",
                          "<strong>Chat is where it's worst</strong> (Case Origin filter), and <strong>Complex functionality</strong> inside chat is steepest (Contact Reason filter).",
                          "<strong>Why:</strong> the chat queue's wait time moved first, then handle time, utilization and declined work (Omni-Channel); first-contact resolution falls with it.",
                          "<strong>Phone is the counter-trend:</strong> its CSAT and first-contact resolution improve.",
                          "<strong>My Service Performance</strong> shows you as one of the agents: it filters on the person viewing, and the deploy gives the presenter's work to whoever deploys."],
                "refresh_note": "Dates move to the deploy week. If the deploy is more than a few weeks old, refresh it before a meeting: Remove, then Deploy."},
}
SI_JOBS = {}        # job id -> {kind, profile, action, lines, state, rc}  (also read by the Ask Claude assistant)
SI_RUNNING = {}     # "{kind}:{profile}" -> job id currently running
SI_ACTIONS = {"check": False, "status": False, "deploy": True, "reset": True}  # action -> writes to the org


def _insights_page(kind):
    p = INSIGHTS[kind]
    return render_template("insights_deploy.html", kind=kind, p=p, active=p["active"])


@app.route("/deploy-sales-insights")
def deploy_sales_insights_page():
    """Deploy Sales Insights (/deploy-sales-insights skill): runs the salesinsights engine."""
    return _insights_page("sales")


@app.route("/deploy-service-insights")
def deploy_service_insights_page():
    """Deploy Service Insights (/deploy-service-insights skill): runs the serviceinsights engine."""
    return _insights_page("service")


def _si_checkpoint(key, kind="sales"):
    p = PROJECT_ROOT / "demos" / INSIGHTS[kind]["dir"] / key / "checkpoint.json"
    if not p.exists():
        return None
    try:
        cp = json.loads(p.read_text())
    except Exception:
        return None
    return {"instance": cp.get("instance"), "done": cp.get("done", []),
            "workspace": (cp.get("workspace") or {}).get("name"), "workspace_label": (cp.get("workspace") or {}).get("label"),
            "sdm": (cp.get("sdm") or {}).get("apiName"), "vizzes": len(cp.get("vizzes") or {}),
            "dashboards": len(cp.get("dashboards") or {}), "streams": len(cp.get("streams") or {}),
            "verify": cp.get("verify"),
            "business_preferences_manual": bool((cp.get("failures") or {}).get("business_preferences"))}


@app.route("/api/<kind>-insights/profiles")
def insights_profiles(kind):
    """Salesforce connections with their org URL and this page's deploy state per connection."""
    from connections import load_full_config
    if kind not in INSIGHTS:
        return jsonify({"ok": False, "error": f"Unknown package {kind!r}"}), 404
    full = load_full_config()
    out = []
    for key, p in full.get("profiles", {}).items():
        sf = p.get("salesforce", {})
        if not (sf.get("refresh_token") and sf.get("client_id")):
            continue
        instance = (p.get("_token_cache") or {}).get("instance_url") or sf.get("sf_login_url", "")
        out.append({"key": key, "label": p.get("label", key), "instance": instance,
                    "active": key == full.get("active_salesforce"),
                    "has_connector": bool(sf.get("connector_sf_id")),
                    "running": SI_RUNNING.get(f"{kind}:{key}"), "deploy": _si_checkpoint(key, kind)})
    return jsonify({"ok": True, "profiles": out})


def _cli_job(label, running_key, cmd, log_path, extra):
    """Run one engine CLI command in the background; the page polls its lines (survives a reload)."""
    import subprocess
    import uuid as _uuid
    job_id = f"si_{_uuid.uuid4().hex[:8]}"
    _prune_jobs(SI_JOBS)
    job = SI_JOBS[job_id] = {"lines": [], "state": "running", "rc": None, **extra}
    SI_RUNNING[running_key] = job_id
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def _run():
        job["lines"].append("$ python3 " + " ".join(cmd[2:]))
        try:
            with open(log_path, "a") as log:
                p = subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, bufsize=1, env={**os.environ, "AIO_NO_BROWSER_REAUTH": "1"})
                for line in p.stdout:
                    job["lines"].append(line.rstrip()); log.write(line); log.flush()
                p.wait()
            job["rc"] = p.returncode
            job["state"] = "done" if p.returncode == 0 else "error"
        except Exception as e:
            job["lines"].append(f"error: {e}"); job["state"] = "error"
        finally:
            SI_RUNNING.pop(running_key, None)

    _start_job(label, _run)
    return job_id


@app.route("/api/<kind>-insights/run", methods=["POST"])
def insights_run(kind):
    """Run one salesinsights / serviceinsights command for a connection in the background."""
    from connections import load_full_config
    if kind not in INSIGHTS:
        return jsonify({"ok": False, "error": f"Unknown package {kind!r}"}), 404
    data = request.get_json() or {}
    action, key = data.get("action"), data.get("profile")
    if action not in SI_ACTIONS:
        return jsonify({"ok": False, "error": f"Unknown action {action!r}"}), 400
    if key not in load_full_config().get("profiles", {}):
        return jsonify({"ok": False, "error": "Pick a Salesforce connection first."}), 400
    if SI_ACTIONS[action] and not data.get("confirmed"):
        return jsonify({"ok": False, "error": "This writes to the org — confirm first."}), 400
    if SI_RUNNING.get(f"{kind}:{key}"):
        return jsonify({"ok": True, "job_id": SI_RUNNING[f"{kind}:{key}"], "already_running": True})
    p = INSIGHTS[kind]
    cmd = [sys.executable, "-u", "-m", p["module"], action, "--profile", key]
    job_id = _cli_job(p["label"], f"{kind}:{key}", cmd, PROJECT_ROOT / "demos" / p["dir"] / key / f"{action}.log",
                      {"kind": kind, "profile": key, "action": action})
    return jsonify({"ok": True, "job_id": job_id})


@app.route("/api/<kind>-insights/job/<job_id>")
def insights_job(kind, job_id):
    """New log lines since ?since=N, the job state, and the connection's checkpoint once finished."""
    job = SI_JOBS.get(job_id)
    if not job:
        return jsonify({"ok": False, "error": "Unknown job (the server may have restarted). Check status."}), 404
    since = int(request.args.get("since", 0))
    return jsonify({"ok": True, "lines": job["lines"][since:], "next": len(job["lines"]), "state": job["state"],
                    "action": job["action"], "profile": job.get("profile"),
                    "deploy": _si_checkpoint(job["profile"], kind) if job["state"] != "running" and job.get("profile") else None})


# ── Configure Service Insights (Advanced): real service history in an org (serviceinsights seed) ──────
SVC_SEED_SAFE = {"plan", "verify", "facts"}
SVC_SEED_WRITES = {"apply", "refresh", "reset", "remove", "flows-restore"}


@app.route("/configure-service-insights")
def configure_service_insights_page():
    return render_template("service_config.html", slug=request.args.get("slug", ""))


@app.route("/api/service-config/demos")
def service_config_demos():
    """Demos with a service_config.json (and their seed checkpoint), plus Rev Intel demos to share accounts with."""
    import re as _re
    seeds, revintel = [], []
    for d in sorted((PROJECT_ROOT / "demos").iterdir()):
        if not d.is_dir() or not _re.fullmatch(r"[a-z0-9_]{2,60}", d.name):
            continue
        cfg_f, cp_f = d / "service_config.json", d / "service_checkpoint.json"
        if cfg_f.exists():
            try:
                cfg = json.loads(cfg_f.read_text())
                cp = json.loads(cp_f.read_text()) if cp_f.exists() else {}
            except (OSError, ValueError):
                continue
            seeds.append({"slug": d.name, "config": cfg, "done": cp.get("done", []), "seed": cp.get("seed"),
                          "build_date": cp.get("build_date"), "paused_flows": sorted(cp.get("paused_flows") or {}),
                          "running": SI_RUNNING.get(f"seed:{d.name}")})
        if (d / "out" / "plan.json").exists() and (d / "config.json").exists():
            revintel.append(d.name)
    return jsonify({"ok": True, "demos": seeds, "revintel_demos": revintel})


@app.route("/api/service-config/save", methods=["POST"])
def service_config_save():
    """Create or update demos/{slug}/service_config.json (only the page's fields; other keys are kept)."""
    data = request.get_json() or {}
    try:
        d = _revintel_dir(data.get("slug"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    if not data.get("org_alias"):
        return jsonify({"ok": False, "error": "Pick the org."}), 400
    d.mkdir(parents=True, exist_ok=True)
    f = d / "service_config.json"
    cfg = json.loads(f.read_text()) if f.exists() else {}
    cfg["org_alias"] = data["org_alias"]
    for k in ("revintel_demo", "customer"):
        if data.get(k):
            cfg[k] = data[k]
        else:
            cfg.pop(k, None)
    prods = [x.strip() for x in (data.get("products") or "").split(",") if x.strip()]
    if prods:
        cfg["products"] = prods
    f.write_text(json.dumps(cfg, indent=1))
    return jsonify({"ok": True, "config": cfg})


@app.route("/api/service-config/run", methods=["POST"])
def service_config_run():
    """Run one `serviceinsights seed demos/{slug} <action>` in the background."""
    data = request.get_json() or {}
    action = data.get("action")
    if action not in SVC_SEED_SAFE | SVC_SEED_WRITES:
        return jsonify({"ok": False, "error": f"Unknown action {action!r}"}), 400
    if action in SVC_SEED_WRITES and not data.get("confirmed"):
        return jsonify({"ok": False, "error": "This writes to the org — confirm first."}), 400
    try:
        d = _revintel_dir(data.get("slug"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    if not (d / "service_config.json").exists():
        return jsonify({"ok": False, "error": "Save the demo first."}), 400
    if SI_RUNNING.get(f"seed:{d.name}"):
        return jsonify({"ok": True, "job_id": SI_RUNNING[f"seed:{d.name}"], "already_running": True})
    cmd = [sys.executable, "-u", "-m", "serviceinsights", "seed", f"demos/{d.name}", action]
    job_id = _cli_job("Configure Service Insights", f"seed:{d.name}", cmd, d / "out" / f"seed_{action}.log",
                      {"kind": "seed", "slug": d.name, "action": action})
    return jsonify({"ok": True, "job_id": job_id})


@app.route("/api/service-config/job/<job_id>")
def service_config_job(job_id):
    job = SI_JOBS.get(job_id)
    if not job:
        return jsonify({"ok": False, "error": "Unknown job (the server may have restarted)."}), 404
    since = int(request.args.get("since", 0))
    return jsonify({"ok": True, "lines": job["lines"][since:], "next": len(job["lines"]), "state": job["state"],
                    "action": job["action"], "slug": job.get("slug")})


# ── Agent Analytics: Salesforce's Agentforce analytics with a customer's agent and story (agentanalytics) ──
AA_SAFE = {"draft", "preflight", "verify"}
AA_WRITES = {"run", "redate", "remove", "refresh"}
AA_INPUTS = ("customer", "industry", "use_case", "agent_name", "problem", "from_demo", "research")


@app.route("/agent-analytics")
def agent_analytics_page():
    return render_template("agent_analytics.html", slug=request.args.get("slug", ""))


@app.route("/api/agent-analytics/demos")
def agent_analytics_demos():
    """Demos with an obs_config.json (their inputs, draft and run state), and built AIO demos to draw the story from."""
    import re as _re
    out, sources = [], []
    for d in sorted((PROJECT_ROOT / "demos").iterdir()):
        if not d.is_dir() or not _re.fullmatch(r"[a-z0-9_]{2,60}", d.name):
            continue
        cfg_f, spec_f, cp_f = d / "obs_config.json", d / "agent_spec.json", d / "obs_checkpoint.json"
        if cfg_f.exists() and (spec_f.exists() or (json.loads(cfg_f.read_text()).get("inputs"))):
            try:
                cfg = json.loads(cfg_f.read_text())
                spec = json.loads(spec_f.read_text()) if spec_f.exists() else None
                cp = json.loads(cp_f.read_text()) if cp_f.exists() else {}
            except (OSError, ValueError):
                continue
            out.append({"slug": d.name, "org_alias": cfg.get("org_alias"), "inputs": cfg.get("inputs") or (spec or {}).get("inputs") or {},
                        "spec": spec, "done": cp.get("done", []), "run_done": cp.get("run_done"),
                        "running": SI_RUNNING.get(f"aa:{d.name}")})
        cpf = d / f"{d.name}_checkpoint.json"
        if cpf.exists() or (d / "service_config.json").exists():
            try:
                company = ((json.loads(cpf.read_text()).get("story_config") or {}).get("company") if cpf.exists()
                           else json.loads((d / "service_config.json").read_text()).get("customer"))
            except (OSError, ValueError):
                company = None
            if company:
                sources.append({"slug": d.name, "company": company})
    return jsonify({"ok": True, "demos": out, "sources": sources})


@app.route("/api/agent-analytics/save", methods=["POST"])
def agent_analytics_save():
    """Create or update demos/{slug}/obs_config.json with the org and the page's story inputs (other keys kept)."""
    data = request.get_json() or {}
    try:
        d = _revintel_dir(data.get("slug"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    if not data.get("org_alias"):
        return jsonify({"ok": False, "error": "Pick the org."}), 400
    d.mkdir(parents=True, exist_ok=True)
    f = d / "obs_config.json"
    cfg = json.loads(f.read_text()) if f.exists() else {}
    cfg["org_alias"] = data["org_alias"]
    cfg["inputs"] = {k: (data.get(k) or "").strip() for k in AA_INPUTS}
    f.write_text(json.dumps(cfg, indent=1))
    return jsonify({"ok": True})


@app.route("/api/agent-analytics/run", methods=["POST"])
def agent_analytics_run():
    """Run one `agentanalytics demos/{slug} <action>` in the background (draft takes the saved inputs)."""
    data = request.get_json() or {}
    action = data.get("action")
    if action not in AA_SAFE | AA_WRITES:
        return jsonify({"ok": False, "error": f"Unknown action {action!r}"}), 400
    if action in AA_WRITES and not data.get("confirmed"):
        return jsonify({"ok": False, "error": "This writes to the org — confirm first."}), 400
    try:
        d = _revintel_dir(data.get("slug"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    f = d / "obs_config.json"
    if not f.exists():
        return jsonify({"ok": False, "error": "Save the demo first."}), 400
    if SI_RUNNING.get(f"aa:{d.name}"):
        return jsonify({"ok": True, "job_id": SI_RUNNING[f"aa:{d.name}"], "already_running": True})
    cmd = [sys.executable, "-u", "-m", "agentanalytics", f"demos/{d.name}", action]
    if action == "draft":
        i = json.loads(f.read_text()).get("inputs") or {}
        missing = [k for k in ("customer", "use_case", "agent_name", "problem") if not i.get(k)]
        if missing:
            return jsonify({"ok": False, "error": "Fill in " + ", ".join(m.replace("_", " ") for m in missing) + "."}), 400
        for k, flag in (("customer", "--customer"), ("use_case", "--use-case"), ("agent_name", "--agent-name"),
                        ("problem", "--problem"), ("industry", "--industry"), ("from_demo", "--from-demo"), ("research", "--research")):
            if i.get(k):
                cmd += [flag, i[k]]
        if (data.get("feedback") or "").strip():
            cmd += ["--feedback", data["feedback"].strip()]
    job_id = _cli_job("Agent Analytics", f"aa:{d.name}", cmd, d / "out" / f"aa_{action}.log",
                      {"kind": "aa", "slug": d.name, "action": action})
    return jsonify({"ok": True, "job_id": job_id})


@app.route("/api/agent-analytics/job/<job_id>")
def agent_analytics_job(job_id):
    job = SI_JOBS.get(job_id)
    if not job:
        return jsonify({"ok": False, "error": "Unknown job (the server may have restarted)."}), 404
    since = int(request.args.get("since", 0))
    return jsonify({"ok": True, "lines": job["lines"][since:], "next": len(job["lines"]), "state": job["state"],
                    "action": job["action"], "slug": job.get("slug")})


@app.route("/transfer-assets")
def transfer_assets_page():
    """Transfer Assets (/transfer-assets skill): copies Tableau Next dashboards between orgs."""
    return render_template("transfer_assets.html")


# Transfer jobs: polled like Sales Insights, so a reload during a long transfer reconnects.
XFER_JOBS = {}      # job id -> {action, slug, lines, state, rc}
XFER_RUNNING = {}   # slug -> job id currently running


def _xfer_slug(target, workspace_label):
    import re as _re
    return "transfer_" + _re.sub(r"[^a-z0-9]+", "_", f"{target}_{workspace_label}".lower()).strip("_")[:60]


@app.route("/api/transfer/login")
def transfer_login():
    """Can this connection log in without a browser? Expired logins get a Reconnect button."""
    import transfer_assets as xfer
    return jsonify(xfer.login_status(request.args.get("profile", "")))


@app.route("/api/transfer/dashboards")
def transfer_dashboards():
    """Read-only: the Tableau Next dashboards in one org."""
    import transfer_assets as xfer
    key = request.args.get("profile", "")
    try:
        return jsonify({"ok": True, "dashboards": xfer.list_dashboards(xfer.Org(key, allow_browser=False))})
    except xfer.AuthError as e:
        return jsonify({"ok": False, "error": str(e), "reconnect": e.reconnect}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": f"Couldn't list dashboards: {e}"}), 400


@app.route("/api/transfer/health", methods=["POST"])
def transfer_health():
    """Read-only: per-dashboard badge state (ok / partial / orphan) for the dashboard list."""
    import transfer_assets as xfer
    data = request.get_json() or {}
    try:
        org = xfer.Org(data.get("profile", ""), allow_browser=False)
        return jsonify({"ok": True, "health": xfer.dashboard_health(org, data.get("dashboards", []))})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/api/transfer/run", methods=["POST"])
def transfer_run():
    """plan (read-only: packages the dashboards, checks the target's data), run (writes to the target)
    or remove (deletes only what this transfer created in the target)."""
    import subprocess
    import uuid as _uuid
    from connections import load_full_config
    data = request.get_json() or {}
    action, src, tgt = data.get("action"), data.get("source"), data.get("target")
    names = [n for n in data.get("dashboards", []) if n]
    label = (data.get("workspace_label") or "").strip()
    profiles = load_full_config().get("profiles", {})
    if action not in ("plan", "run", "remove"):
        return jsonify({"ok": False, "error": f"Unknown action {action!r}"}), 400
    if src not in profiles or tgt not in profiles:
        return jsonify({"ok": False, "error": "Pick a source and a target connection."}), 400
    if src == tgt:
        return jsonify({"ok": False, "error": "The source and target must be different orgs."}), 400
    if not names or not label:
        return jsonify({"ok": False, "error": "Pick at least one dashboard and name the workspace."}), 400
    if action in ("run", "remove") and not data.get("confirmed"):
        return jsonify({"ok": False, "error": "This writes to the target org — confirm first."}), 400
    slug = _xfer_slug(tgt, label)
    if XFER_RUNNING.get(slug):
        return jsonify({"ok": True, "job_id": XFER_RUNNING[slug], "slug": slug, "already_running": True})
    job_id = f"xf_{_uuid.uuid4().hex[:8]}"
    _prune_jobs(XFER_JOBS)
    job = XFER_JOBS[job_id] = {"action": action, "slug": slug, "lines": [], "state": "running", "rc": None}
    XFER_RUNNING[slug] = job_id
    cmd = [sys.executable, "-u", "transfer_assets.py", action, "--source", src, "--target", tgt,
           "--dashboards", ",".join(names), "--slug", slug]
    if action == "plan":
        cmd.append("--fresh")
    elif action == "run":
        cmd += ["--workspace-label", label]

    def _run():
        job["lines"].append("$ python3 " + " ".join(cmd[2:]))
        try:
            log_path = PROJECT_ROOT / "demos" / slug / f"transfer_{action}.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "a") as log:
                # No hidden browser logins from a background job: an expired token prints AUTH_ERROR instead
                env = dict(os.environ, AIO_NO_BROWSER_REAUTH="1")
                p = subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, bufsize=1, env=env)
                for line in p.stdout:
                    job["lines"].append(line.rstrip()); log.write(line); log.flush()
                p.wait()
            job["rc"] = p.returncode
            job["state"] = "done" if p.returncode == 0 else "error"
        except Exception as e:
            job["lines"].append(f"error: {e}"); job["state"] = "error"
        finally:
            XFER_RUNNING.pop(slug, None)

    _start_job("Transfer Assets", _run)
    return jsonify({"ok": True, "job_id": job_id, "slug": slug})


@app.route("/api/transfer/job/<job_id>")
def transfer_job(job_id):
    """New log lines since ?since=N, the job state, and the transfer checkpoint once finished."""
    job = XFER_JOBS.get(job_id)
    if not job:
        return jsonify({"ok": False, "error": "Unknown job (the server may have restarted)."}), 404
    since = int(request.args.get("since", 0))
    cp = None
    if job["state"] != "running":
        p = PROJECT_ROOT / "demos" / job["slug"] / f"{job['slug']}_transfer_checkpoint.json"
        cp = json.loads(p.read_text()) if p.exists() else None
    return jsonify({"ok": True, "lines": job["lines"][since:], "next": len(job["lines"]), "state": job["state"],
                    "action": job["action"], "slug": job["slug"], "checkpoint": cp})


# ── Customer Q&A (/customer-qa skill): a customer's questions on one branded page ──
QA_JOBS = {}      # job id -> {action, slug, lines, state, rc}
QA_RUNNING = {}   # slug -> job id currently running
QA_FILES = {"logo": None, "html": "html", "picture": "picture", "cloud_picture": "image"}


def _qa_slug(text):
    from dataapps.common import slugify
    s = slugify(text or "")
    return s if s.endswith("_qa") else (s + "_qa" if s else "")


def _qa_dir(slug):
    if not re.fullmatch(r"[a-z0-9_]{1,80}", slug or ""):
        abort(400)
    return PROJECT_ROOT / "demos" / slug


def _qa_json(p):
    return json.loads(p.read_text()) if p.exists() else None


@app.route("/customer-qa")
def customer_qa_page():
    """Customer Q&A (/customer-qa skill): brand → questions → draft → build → publish."""
    return render_template("customer_qa.html", slug=request.args.get("slug", ""))


@app.route("/api/customer-qa/list")
def customer_qa_list():
    """The Q&A pages already started on this machine, newest first."""
    out = []
    for p in (PROJECT_ROOT / "demos").glob("*/*_qa_brand.json"):
        slug = p.parent.name
        spec = _qa_json(p.parent / f"{slug}_qa.json") or {}
        brand = _qa_json(p) or {}
        out.append({"slug": slug, "company": spec.get("company") or brand.get("company", slug),
                    "title": spec.get("title", ""), "updated": max(f.stat().st_mtime for f in p.parent.glob(f"{slug}_qa*"))})
    return jsonify({"ok": True, "items": sorted(out, key=lambda x: -x["updated"])})


@app.route("/api/customer-qa/state")
def customer_qa_state():
    """Everything saved for one Q&A: brand, inputs, spec + its check, build and publish results."""
    import customer_qa as Q
    slug = request.args.get("slug", "")
    d = _qa_dir(slug)
    spec = _qa_json(d / f"{slug}_qa.json")
    check = None
    if spec:
        s = dict(spec, brand=spec.get("brand") or _qa_json(d / f"{slug}_qa_brand.json") or {})
        errors, warnings = Q.check(s)
        check = {"errors": errors, "warnings": warnings}
    qcp = _qa_json(d / f"{slug}_qa_checkpoint.json") or {}
    return jsonify({"ok": True, "slug": slug, "brand": _qa_json(d / f"{slug}_qa_brand.json"),
                    "input": _qa_json(d / f"{slug}_qa_input.json"), "spec": spec, "check": check, "published": qcp,
                    "built": bool(qcp.get("html") and (d / qcp["html"]).exists()), "running": QA_RUNNING.get(slug)})


@app.route("/api/customer-qa/brand", methods=["POST"])
def customer_qa_brand():
    """Logo, main color and fonts from the company's site (about 10-30 s; read-only on the site)."""
    import customer_qa as Q
    data = request.get_json() or {}
    company, url = (data.get("company") or "").strip(), (data.get("url") or "").strip()
    if not company or not url:
        return jsonify({"ok": False, "error": "Enter the company name and its website."}), 400
    if not url.startswith("http"):
        url = "https://" + url
    slug = data.get("slug") or _qa_slug(company)
    _qa_dir(slug)
    try:
        return jsonify({"ok": True, "slug": slug, "brand": Q.brand(slug, company, url)})
    except Exception as e:
        return jsonify({"ok": False, "error": f"Couldn't read {url}: {e}"}), 400


@app.route("/api/customer-qa/brand-color", methods=["POST"])
def customer_qa_brand_color():
    """Save the SE's choice of primary color (one of the palette, or typed)."""
    data = request.get_json() or {}
    slug, color = data.get("slug", ""), (data.get("primary") or "").strip()
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
        return jsonify({"ok": False, "error": "Use a hex color like #8DC640."}), 400
    p = _qa_dir(slug) / f"{slug}_qa_brand.json"
    brand = _qa_json(p)
    if brand is None:
        return jsonify({"ok": False, "error": "Find the brand first."}), 400
    brand["primary"] = color.upper()
    p.write_text(json.dumps(brand, indent=2))
    sp = _qa_dir(slug) / f"{slug}_qa.json"
    spec = _qa_json(sp)
    if spec and spec.get("brand"):          # a spec with its own brand block follows the new color too
        spec["brand"]["primary"] = brand["primary"]
        sp.write_text(json.dumps(spec, indent=2, ensure_ascii=False))
    return jsonify({"ok": True, "brand": brand})


@app.route("/api/customer-qa/file/<slug>/<kind>")
def customer_qa_file(slug, kind):
    """The logo, the HTML page (?download=1 to save it) and the pictures, from that Q&A's folder only."""
    if kind not in QA_FILES:
        abort(404)
    d = _qa_dir(slug)
    if kind == "logo":
        hits = [d / f"data_app_logo.{e}" for e in ("png", "svg", "jpg", "webp") if (d / f"data_app_logo.{e}").exists()]
        if not hits:
            abort(404)
        return send_file(hits[0])
    name = (_qa_json(d / f"{slug}_qa_checkpoint.json") or {}).get(QA_FILES[kind]) or ""
    f = d / os.path.basename(name)
    if not name or not f.exists():
        abort(404)
    return send_file(f, as_attachment=request.args.get("download") == "1", max_age=0)


@app.route("/api/customer-qa/run", methods=["POST"])
def customer_qa_run():
    """draft (Claude writes the page from the questions, ~2-4 min), build (HTML + picture), publish (also the
    Tableau Cloud data app: writes to the site) or remove (deletes only what publish created)."""
    import uuid as _uuid
    data = request.get_json() or {}
    action, slug = data.get("action"), data.get("slug", "")
    d = _qa_dir(slug)
    if action not in ("draft", "build", "publish", "remove"):
        return jsonify({"ok": False, "error": f"Unknown action {action!r}"}), 400
    if action in ("publish", "remove") and not data.get("confirmed"):
        return jsonify({"ok": False, "error": "This writes to Tableau Cloud — confirm first."}), 400
    cmd = [sys.executable, "-u", "customer_qa.py", "build" if action == "publish" else action, "--slug", slug]
    if action == "draft":
        company = (data.get("company") or "").strip()
        text = (data.get("questions") or "").strip()
        if not company:
            return jsonify({"ok": False, "error": "Enter the company name in step 1."}), 400
        if not text and not data.get("feedback"):
            return jsonify({"ok": False, "error": "Paste the questions or upload a file in step 2."}), 400
        qfile = d / f"{slug}_qa_questions.txt"
        if text:
            qfile.write_text(text)
        cmd += ["--company", company, "--theme", data.get("theme") or "dark",
                "--compare", "|".join(c.strip() for c in (data.get("compare") or []) if c and c.strip()),
                "--exclude", ",".join(n.strip() for n in (data.get("exclude_names") or []) if n.strip())]
        if qfile.exists():
            cmd += ["--questions-file", str(qfile)]
        if data.get("feedback"):
            cmd += ["--feedback", data["feedback"]]
    elif action == "publish":
        if not data.get("profile") or not data.get("project"):
            return jsonify({"ok": False, "error": "Pick a Tableau Cloud connection and a project."}), 400
        cmd += ["--profile", data["profile"], "--project", data["project"]]
    if QA_RUNNING.get(slug):
        return jsonify({"ok": True, "job_id": QA_RUNNING[slug], "slug": slug, "already_running": True})
    job_id = f"qa_{_uuid.uuid4().hex[:8]}"
    _prune_jobs(QA_JOBS)
    job = QA_JOBS[job_id] = {"action": action, "slug": slug, "lines": [], "state": "running", "rc": None}
    QA_RUNNING[slug] = job_id

    def _run():
        job["lines"].append("$ python3 " + " ".join(c if " " not in c else repr(c) for c in cmd[2:]))
        try:
            with open(d / f"customer_qa_{action}.log", "a") as log:
                env = dict(os.environ, AIO_NO_BROWSER_REAUTH="1")
                p = subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, bufsize=1, env=env)
                for line in p.stdout:
                    job["lines"].append(line.rstrip()); log.write(line); log.flush()
                p.wait()
            job["rc"] = p.returncode
            job["state"] = "done" if p.returncode == 0 else "error"
        except Exception as e:
            job["lines"].append(f"error: {e}"); job["state"] = "error"
        finally:
            QA_RUNNING.pop(slug, None)

    _start_job("Customer Q&A", _run)
    return jsonify({"ok": True, "job_id": job_id, "slug": slug})


@app.route("/api/customer-qa/job/<job_id>")
def customer_qa_job(job_id):
    """New log lines since ?since=N and the job state (the page reloads the Q&A's state when it ends)."""
    job = QA_JOBS.get(job_id)
    if not job:
        return jsonify({"ok": False, "error": "Unknown job (the server may have restarted)."}), 404
    since = int(request.args.get("since", 0))
    return jsonify({"ok": True, "lines": job["lines"][since:], "next": len(job["lines"]), "state": job["state"],
                    "action": job["action"], "slug": job["slug"]})


# ── Data apps (/data-app skill): Tableau Next and Tableau Cloud ──────────────
DATA_APP_PLATFORMS = {"next": {"title": "Data Apps for Tableau Next", "conn": "salesforce"},
                      "cloud": {"title": "Data Apps for Tableau Cloud", "conn": "tableau_cloud"}}
DA_JOBS = {}      # job id -> {platform, action, slug, lines, state, rc}
DA_RUNNING = {}   # (platform, slug) -> job id currently running


@app.route("/data-apps/<platform>")
def data_apps_page(platform):
    if platform not in DATA_APP_PLATFORMS:
        return redirect("/")
    return render_template("data_apps.html", platform=platform, title=DATA_APP_PLATFORMS[platform]["title"],
                           slug=request.args.get("slug", ""))


@app.route("/api/data-apps/<platform>/profiles")
def data_apps_profiles(platform):
    """The connections this platform builds on (Next also needs the connection's MCP login)."""
    from connections import list_connections, load_full_config
    if platform not in DATA_APP_PLATFORMS:
        return jsonify({"ok": False, "error": "Unknown platform"}), 404
    full = load_full_config()
    out = []
    for c in list_connections(full, DATA_APP_PLATFORMS[platform]["conn"]):
        p = full["profiles"][c["key"]]
        if platform == "next":
            sf = p.get("salesforce", {})
            out.append({"key": c["key"], "label": c["label"], "active": c["active_salesforce"],
                        "instance": (p.get("_token_cache") or {}).get("instance_url") or sf.get("sf_login_url", ""),
                        "mcp": bool(sf.get("mcp_client_id") and sf.get("mcp_refresh_token"))})
        else:
            tc = p.get("tableau", {})
            out.append({"key": c["key"], "label": c["label"], "active": c["active_tableau_cloud"],
                        "instance": f"{tc.get('server_url', '')} · {tc.get('site_name', '')}"})
    return jsonify({"ok": True, "profiles": out})


@app.route("/api/data-apps/<platform>/sources")
def data_apps_sources(platform):
    """Read-only: the semantic models / datasources and workspaces / projects, AIO demos first."""
    if platform not in DATA_APP_PLATFORMS:
        return jsonify({"ok": False, "error": "Unknown platform"}), 404
    try:
        engine = __import__(f"dataapps.{platform}", fromlist=["sources"])
        return jsonify({"ok": True, **engine.sources(request.args.get("profile", ""))})
    except SystemExit as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        reconnect = type(e).__name__ in ("AuthError", "ReauthRequired")
        return jsonify({"ok": False, "error": f"Couldn't list sources: {e}", "reconnect": reconnect}), 400


@app.route("/api/data-apps/<platform>/app")
def data_apps_app(platform):
    """The data app recorded for a source (by its demo folder or source name), if any."""
    from dataapps import common as DA
    if platform not in DATA_APP_PLATFORMS:
        return jsonify({"ok": False, "error": "Unknown platform"}), 404
    slug = request.args.get("slug") or ""
    if not slug and request.args.get("source"):
        demo_slug, _ = DA.demo_for_source(platform, request.args["source"])
        slug = demo_slug or DA.slugify(request.args.get("source_name") or request.args["source"])
    cp = DA.load_cp(slug, platform) if slug else {}
    return jsonify({"ok": True, "slug": slug, "app": cp or None})


@app.route("/api/data-apps/<platform>/context")
def data_apps_context(platform):
    """The files attached to an app (names and types; text is sent back too so a rebuild keeps them)."""
    from dataapps import common as DA
    slug = DA.slugify(request.args.get("slug") or "")
    return jsonify({"ok": True, "files": DA.load_context(slug) if slug else []})


@app.route("/api/data-apps/<platform>/apps")
def data_apps_list(platform):
    """Data apps already built on a connection, for the page's "Show app" picker."""
    from dataapps import common as DA
    if platform not in DATA_APP_PLATFORMS:
        return jsonify({"ok": False, "error": "Unknown platform"}), 404
    return jsonify({"ok": True, "apps": DA.existing_apps(platform, request.args.get("profile") or "")})


@app.route("/api/data-apps/<platform>/demo")
def data_apps_demo(platform):
    """An AIO demo's connection and source for this platform (for a link from My Demos)."""
    from dataapps import common as DA
    slug = request.args.get("slug", "")
    for s, cp in DA.demo_checkpoints():
        if s != slug:
            continue
        if platform == "next" and cp.get("sdm_api"):
            return jsonify({"ok": True, "demo": {"profile": cp.get("_next_profile_key") or cp.get("_profile_key"),
                                                 "source": cp["sdm_api"]}})
        if platform == "cloud" and cp.get("pulse_datasource_id"):
            return jsonify({"ok": True, "demo": {"profile": cp.get("_pulse_profile_key") or cp.get("_profile_key"),
                                                 "source": cp["pulse_datasource_id"]}})
    return jsonify({"ok": False})


@app.route("/api/data-apps/<platform>/embed")
def data_apps_embed(platform):
    """What the page needs to show the live app: a fresh sign-in credential, never stored or logged."""
    from dataapps import common as DA, embed as E
    slug = DA.slugify(request.args.get("slug", ""))
    cp = DA.load_cp(slug, platform) if slug else {}
    if not cp.get("url"):
        return jsonify({"ok": False, "error": "Build the app first."}), 400
    origin = request.host_url.rstrip("/")
    try:
        if platform == "next":
            if not E.next_trusted(cp["profile"], origin):
                return jsonify({"ok": False, "needs_trust": True, "origin": origin,
                                "error": f"The org doesn't let {origin} show Tableau Next content yet."}), 409
            return jsonify({"ok": True, "app": cp["app_name"], **E.next_embed(cp["profile"])})
        return jsonify({"ok": True, **E.cloud_embed(cp, origin)})
    except SystemExit as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except E.NeedsSetup as e:
        return jsonify({"ok": False, "needs_setup": True, "error": str(e)}), 409


@app.route("/api/data-apps/<platform>/embed/setup", methods=["POST"])
def data_apps_embed_setup(platform):
    """One-time, confirmed: Next adds this page's origin to the org's Trusted Domains for Inline Frames;
    Cloud creates AIO's connected app on the site (both are needed to show the live app here)."""
    from dataapps import common as DA, embed as E
    data = request.get_json() or {}
    if not data.get("confirmed"):
        return jsonify({"ok": False, "error": "Confirm first."}), 400
    cp = DA.load_cp(DA.slugify(data.get("slug", "")), platform)
    if not cp.get("profile"):
        return jsonify({"ok": False, "error": "Build the app first."}), 400
    origin = request.host_url.rstrip("/")
    try:
        if platform == "next":
            return jsonify({"ok": True, **E.next_trust(cp["profile"], origin)})
        return jsonify({"ok": True, **E.cloud_setup(cp["profile"], origin)})
    except SystemExit as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/api/data-apps/<platform>/image/<slug>")
def data_apps_image(platform, slug):
    """The picture of a published app: Cloud's rendered view, or Next's screenshot from the org."""
    from dataapps import common as DA
    cp = DA.load_cp(slug, platform)
    path = cp.get("image") or ""
    if not path or not os.path.exists(path) or not os.path.abspath(path).startswith(str(PROJECT_ROOT / "demos")):
        return "", 404
    return send_file(path, mimetype="image/jpeg" if path.endswith(".jpg") else "image/png", max_age=0)


@app.route("/data-apps/next/live/<slug>")
def data_apps_live(slug):
    """A Next data app running in AIO: its own build, with AIO answering its queries (dataapps/live.py)."""
    from dataapps import common as DA, live as L
    cp = DA.load_cp(slug, "next")
    doc = L.srcdoc(slug)
    if not doc:
        return ("No live copy of this app yet. On the Data Apps page, use Refresh picture: it also keeps the "
                "app's build for this view."), 404
    return render_template("data_app_live.html", label=cp.get("label") or slug, url=cp.get("url", ""),
                           instance=cp.get("instance", "the org"), revision=cp.get("live_revision") or cp.get("revision"),
                           srcdoc=doc, data_url=f"/api/data-apps/next/live/{slug}/data",
                           embed=request.args.get("embed") == "1")


@app.route("/api/data-apps/next/live/<slug>/data", methods=["POST"])
def data_apps_live_data(slug):
    """One of the app's data requests, checked against the org host's read-only list, run with AIO's token."""
    from dataapps import live as L
    m = request.get_json() or {}
    try:
        status, text = L.request(slug, m.get("method"), m.get("url"), m.get("body"))
    except Exception as ex:   # token / network: tell the app, don't crash the page
        status, text = 502, json.dumps([{"errorCode": "AIO_PROXY", "message": str(ex)[:500]}])
    return jsonify({"status": status, "bodyText": text})


@app.route("/api/data-apps/<platform>/run", methods=["POST"])
def data_apps_run(platform):
    """build (writes the app to the org/site; with feedback it revises the app) or remove (deletes only the app)."""
    from dataapps import common as DA
    if platform not in DATA_APP_PLATFORMS:
        return jsonify({"ok": False, "error": "Unknown platform"}), 404
    data = request.get_json() or {}
    action = data.get("action")
    if action not in ("build", "remove", "plan", "describe", "shot"):
        return jsonify({"ok": False, "error": f"Unknown action {action!r}"}), 400
    if action not in ("plan", "shot") and not data.get("confirmed"):
        return jsonify({"ok": False, "error": "This writes to the org — confirm first."}), 400
    slug = DA.slugify(data.get("slug") or "") if data.get("slug") else ""
    if action in ("plan", "describe"):
        # No data yet: design it from the description, mock it, (describe:) load it and build the app
        company, desc = (data.get("company") or "").strip(), (data.get("description") or "").strip()
        if not (company and desc) or not data.get("profile"):
            return jsonify({"ok": False, "error": "Pick a connection, then give the customer and describe the app."}), 400
        slug = slug or DA.slugify(f"{company} {desc[:40]}")
        cmd = [sys.executable, "-u", "-m", "dataapps", platform, "describe", "--profile", data["profile"],
               "--company", company[:200], "--description", desc[:4000], "--slug", slug]
        if action == "plan":
            cmd.append("--plan")
        ask = "\n\n".join(x for x in ((data.get("ask") or "").strip()[:4000], DA.design_brief(data.get("design"))) if x)
        if ask:   # the brief (existing data) and the SE's answers to the design questions
            cmd += ["--ask", ask[:6000]]
    elif action == "build":
        profile, source, dest = data.get("profile"), data.get("source"), data.get("dest")
        if not (profile and source and dest):
            return jsonify({"ok": False, "error": "Pick a connection, a data source and where to publish."}), 400
        if not slug:
            demo_slug, _ = DA.demo_for_source(platform, source)
            slug = demo_slug or DA.slugify(data.get("source_name") or source)
        cmd = [sys.executable, "-u", "-m", "dataapps", platform, "build", "--profile", profile, "--source", source,
               "--dest", dest, "--slug", slug]
        ask = "\n\n".join(x for x in ((data.get("ask") or "").strip()[:4000], DA.design_brief(data.get("design"))) if x)
        if ask:   # the brief (existing data) and the SE's answers to the design questions
            cmd += ["--ask", ask[:6000]]
        if (data.get("feedback") or "").strip():
            cmd += ["--feedback", data["feedback"].strip()[:4000]]
    elif action == "shot":   # read-only: a fresh picture of the deployed Next app
        if platform != "next" or not slug:
            return jsonify({"ok": False, "error": "Pictures are for Tableau Next apps."}), 400
        cmd = [sys.executable, "-u", "-m", "dataapps", "next", "shot", "--slug", slug]
    else:
        if not slug:
            return jsonify({"ok": False, "error": "No app to remove."}), 400
        cmd = [sys.executable, "-u", "-m", "dataapps", platform, "remove", "--slug", slug]
    if DA_RUNNING.get((platform, slug)):
        return jsonify({"ok": True, "job_id": DA_RUNNING[(platform, slug)], "slug": slug, "already_running": True})
    if action in ("build", "plan", "describe") and "context" in data:
        DA.save_context(slug, data["context"])   # the SE's files: read by every Claude call for this app
    job_id = _da_start(platform, slug, action, cmd)
    return jsonify({"ok": True, "job_id": job_id, "slug": slug})


def _da_start(platform, slug, action, cmd, chat=False):
    """Run one dataapps command in the background; a chat job posts its outcome back into the app's chat."""
    import subprocess
    import uuid as _uuid
    job_id = f"da_{_uuid.uuid4().hex[:8]}"
    _prune_jobs(DA_JOBS)
    job = DA_JOBS[job_id] = {"platform": platform, "action": action, "slug": slug, "lines": [], "state": "running",
                             "rc": None, "chat": chat, "started": time.time()}
    DA_RUNNING[(platform, slug)] = job_id

    def _run():
        job["lines"].append("$ python3 " + " ".join(cmd[2:]))
        try:
            log_path = PROJECT_ROOT / "demos" / slug / f"data_app_{platform}_{action}.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "a") as log:
                # No hidden browser logins from a background job: an expired token fails with a message instead
                env = dict(os.environ, AIO_NO_BROWSER_REAUTH="1")
                p = subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, bufsize=1, env=env)
                for line in p.stdout:
                    job["lines"].append(line.rstrip()); log.write(line); log.flush()
                p.wait()
            job["rc"] = p.returncode
            job["state"] = "done" if p.returncode == 0 else "error"
        except Exception as e:
            job["lines"].append(f"error: {e}"); job["state"] = "error"
        finally:
            DA_RUNNING.pop((platform, slug), None)
            if chat:
                _da_chat_outcome(platform, slug, job)

    _start_job(DATA_APP_PLATFORMS[platform]["title"], _run)
    return job_id


def _da_chat_outcome(platform, slug, job):
    """The assistant's reply once a chat change finishes: what Claude changed, or why it stopped."""
    from dataapps import common as DA
    cp = DA.load_cp(slug, platform)
    if job["state"] == "done":
        app_ = cp.get("app") or {}
        if job["action"] == "undo":
            text = "Done: I put the previous version back and republished it."
        else:
            text = app_.get("changes") or app_.get("summary") or "Done: the app is republished."
        ver = f" (revision {cp.get('revision')})" if platform == "next" and cp.get("revision") else ""
        msg = {"role": "assistant", "text": text + ver, "url": cp.get("url"), "ok": True}
    else:
        # The error is the job's last line; earlier ones can be the echoed request, so don't join them
        tail = [l for l in job["lines"] if l.strip() and not l.startswith("  note") and not l.startswith("[")][-1:]
        pend = cp.get("pending") if job["action"] == "build" else None
        if pend:   # Claude finished; only the publish failed. Remember the request so sending it again reuses it
            pend["request"] = next((m["text"] for m in reversed(cp.get("chat", [])) if m.get("role") == "user"), "")
            head = ("That change didn't go through, and the app in the org is unchanged. Claude's version of it is "
                    "saved: say \"try again\" to publish it without rewriting it. ")
        else:
            head = "That change didn't go through, and the app is unchanged. "
        msg = {"role": "assistant", "ok": False, "text": head + (tail[0].strip()[:400] if tail else "")}
    msg["at"] = time.strftime("%Y-%m-%d %H:%M")
    cp.setdefault("chat", []).append(msg)
    DA.save_cp(slug, platform, cp)


CHAT_SYSTEM = """You help a Salesforce SE adjust a data app they built for a demo. Decide what their latest message is:
- "change": they want the app changed (layout, charts, KPIs, colors, wording, what is shown, filters, the map...).
- "question": they ask about the app or its data (what a number means, where something is, how it works).
- "undo": they want the previous version back.
- "retry": they ask to try the last change again after it failed ("try again", "retry", "publish it").
Return ONE JSON object and nothing else: {"intent": "change"|"question"|"undo"|"retry", "answer": "..."}.
For a question, "answer" is 2-4 plain sentences from the app context below (never invent numbers that aren't in it).
For a change, "answer" is one short sentence saying what you'll do. For undo and retry, "answer" is empty."""


@app.route("/api/data-apps/<platform>/questions", methods=["POST"])
def data_apps_questions(platform):
    """POST {company, brief, source_name, context}: Claude's questions about the app's look, asked before a build."""
    from dataapps import common as DA
    if platform not in DATA_APP_PLATFORMS:
        return jsonify({"ok": False, "error": "Unknown platform"}), 404
    data = request.get_json(silent=True) or {}
    try:
        qs = DA.design_questions((data.get("company") or "")[:200], (data.get("brief") or "")[:4000],
                                 data.get("context"), (data.get("source_name") or "")[:200])
    except (Exception, SystemExit) as e:   # no Claude credentials raise SystemExit
        return jsonify({"ok": False, "error": f"Couldn't get design questions: {str(e)[:300]}"})
    return jsonify({"ok": True, "questions": qs})


@app.route("/api/data-apps/<platform>/chat", methods=["GET", "POST"])
def data_apps_chat(platform):
    """GET: the app's chat. POST {slug, message}: answer a question, or start a revise / undo job for a change."""
    from dataapps import common as DA
    if platform not in DATA_APP_PLATFORMS:
        return jsonify({"ok": False, "error": "Unknown platform"}), 404
    data = request.get_json(silent=True) or {}
    slug = DA.slugify(data.get("slug") or request.args.get("slug") or "")
    cp = DA.load_cp(slug, platform) if slug else {}
    if request.method == "GET":
        return jsonify({"ok": True, "chat": cp.get("chat", []), "versions": len(cp.get("history", [])),
                        "running": DA_RUNNING.get((platform, slug))})
    message = (data.get("message") or "").strip()[:2000]
    if not message:
        return jsonify({"ok": False, "error": "Type a message first."}), 400
    if not cp.get("app"):
        return jsonify({"ok": False, "error": "Build the app first, then chat to adjust it."}), 400
    if DA_RUNNING.get((platform, slug)):
        return jsonify({"ok": False, "error": "A change is still being made. Wait for it to finish."}), 409
    chat = cp.setdefault("chat", [])
    chat.append({"role": "user", "text": message, "at": time.strftime("%Y-%m-%d %H:%M")})
    DA.save_cp(slug, platform, cp)
    app_ = cp["app"]
    demo_cp = {}
    if cp.get("demo"):
        p = PROJECT_ROOT / "demos" / cp["demo"] / f"{cp['demo']}_checkpoint.json"
        demo_cp = json.loads(p.read_text()) if p.exists() else {}
    recent = "\n".join(f"{m['role']}: {m['text']}" for m in chat[-8:])
    context = (f"App: {cp.get('title') or cp.get('label') or cp.get('app_name')} ({DATA_APP_PLATFORMS[platform]['title']})\n"
               f"Summary: {app_.get('summary', '')}\nFindings: {json.dumps(app_.get('findings', []))}\n"
               f"Story: {DA.story_brief(demo_cp)}\nEarlier versions kept: {len(cp.get('history', []))}\n\n"
               f"Conversation so far:\n{recent}")
    try:
        raw = DA.quick_claude(CHAT_SYSTEM, context)
        m = re.search(r"\{.*\}", raw, re.S)
        decided = json.loads(m.group(0)) if m else {"intent": "change", "answer": ""}
    except SystemExit as e:
        chat.pop(); DA.save_cp(slug, platform, cp)
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception:
        decided = {"intent": "change", "answer": ""}
    intent = decided.get("intent", "change")
    if intent == "question":
        chat.append({"role": "assistant", "text": decided.get("answer") or "I couldn't answer that from the app.",
                     "at": time.strftime("%Y-%m-%d %H:%M"), "ok": True})
        DA.save_cp(slug, platform, cp)
        return jsonify({"ok": True, "mode": "answer", "chat": chat})
    if intent == "undo":
        if not cp.get("history"):
            chat.append({"role": "assistant", "text": "There is no earlier version to go back to yet.", "ok": True,
                         "at": time.strftime("%Y-%m-%d %H:%M")})
            DA.save_cp(slug, platform, cp)
            return jsonify({"ok": True, "mode": "answer", "chat": chat})
        cmd = [sys.executable, "-u", "-m", "dataapps", platform, "undo", "--slug", slug]
        action = "undo"
    else:
        # The change, with the recent conversation so "make that bigger" resolves. A change Claude already
        # wrote whose publish failed is published as it is on a retry or the same request sent again
        # (the build matches it by this feedback text), with no new Claude call.
        pend = cp.get("pending") if platform == "next" else None
        if pend and pend.get("feedback") and (intent == "retry" or message == pend.get("request")):
            feedback = pend["feedback"]
            decided["answer"] = "Publishing the change I already wrote for that request."
        else:
            feedback = "Recent conversation with the SE about this app:\n" + recent + "\n\nMake the latest request."
        if platform == "next":
            source, dest = cp.get("sdm"), cp.get("workspace")
        else:
            source, dest = cp.get("datasource_id"), cp.get("project_id")
        cmd = [sys.executable, "-u", "-m", "dataapps", platform, "build", "--profile", cp["profile"], "--source", source,
               "--dest", dest, "--slug", slug, "--feedback", feedback[:6000]]
        action = "build"
    if decided.get("answer"):
        chat.append({"role": "assistant", "text": decided["answer"], "at": time.strftime("%Y-%m-%d %H:%M"), "ok": True,
                     "working": True})
        DA.save_cp(slug, platform, cp)
    job_id = _da_start(platform, slug, action, cmd, chat=True)
    return jsonify({"ok": True, "mode": "job", "job_id": job_id, "chat": chat})


@app.route("/api/data-apps/job/<job_id>")
def data_apps_job(job_id):
    """New log lines since ?since=N, the job state, and the app checkpoint once finished."""
    from dataapps import common as DA
    job = DA_JOBS.get(job_id)
    if not job:
        return jsonify({"ok": False, "error": "Unknown job (the server may have restarted)."}), 404
    since = int(request.args.get("since", 0))
    cp = DA.load_cp(job["slug"], job["platform"]) if job["state"] != "running" else None
    return jsonify({"ok": True, "lines": job["lines"][since:], "next": len(job["lines"]), "state": job["state"],
                    "action": job["action"], "slug": job["slug"], "app": cp or None, "chat": job.get("chat", False),
                    "elapsed": round(time.time() - job.get("started", time.time())),
                    "source": _data_app_source(job) if job["state"] == "done" and job["action"] == "describe" else None})


def _data_app_source(job):
    """After a describe build: the new demo's source, so the page can select it like any AIO demo."""
    from dataapps import common as DA
    for s, cp in DA.demo_checkpoints():
        if s == job["slug"]:
            return cp.get("sdm_api") if job["platform"] == "next" else cp.get("pulse_datasource_id")
    return None


@app.route("/update-rev-intel")
def update_rev_intel_page():
    return render_template("rev_intel.html", slug=request.args.get("slug", ""))


@app.route("/api/rev-intel/orgs")
def rev_intel_orgs():
    """Connected sf CLI orgs (the revintel engine writes through the sf CLI)."""
    import subprocess
    try:
        from org_bootstrap import cli_body   # the CLI's answer can be in stderr ("[stdout-intercepted]")
        res = (cli_body(subprocess.run(["sf", "org", "list", "--json"], capture_output=True, text=True, timeout=60))
               or {}).get("result", {})
        orgs = [{"alias": o.get("alias") or o.get("username"), "username": o.get("username"),
                 "instance": o.get("instanceUrl")}
                for o in res.get("nonScratchOrgs", []) + res.get("scratchOrgs", [])
                if o.get("connectedStatus") == "Connected"]
        return jsonify({"ok": True, "orgs": orgs})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/rev-intel/demos")
def rev_intel_demos():
    """Rev Intel demos already in demos/ (saved answers or a plan), for the page's "Continue an existing demo"."""
    import re as _re
    out = []
    for d in sorted((PROJECT_ROOT / "demos").iterdir()):
        req_f, plan_f = d / "rev_intel_request.json", d / "out" / "plan.json"
        if not d.is_dir() or not (req_f.exists() or plan_f.exists()) or not _re.fullmatch(r"[a-z0-9_]{2,60}", d.name):
            continue
        req, cfg = {}, {}
        try:
            req = json.loads(req_f.read_text()) if req_f.exists() else {}
            if (d / "config.json").exists():
                cfg = json.loads((d / "config.json").read_text())
        except (OSError, ValueError):
            pass
        customer = req.get("customer") or cfg.get("CUSTOMER_LABEL") or ""
        org = req.get("org_alias") or cfg.get("ORG_ALIAS") or ""
        if not (customer and org):   # a config.py demo (CLI-built): read its labels without running it
            for py in d.glob("*config.py"):
                src = py.read_text(errors="replace")
                m = _re.search(r'^CUSTOMER_LABEL\s*=\s*["\']([^"\']+)', src, _re.M)
                customer = customer or (m.group(1) if m else "")
                m = _re.search(r'^ORG_ALIAS\s*=\s*["\']([^"\']+)', src, _re.M)
                org = org or (m.group(1) if m else "")
        planned = ""
        if plan_f.exists():
            import time as _t
            planned = _t.strftime("%Y-%m-%d", _t.localtime(plan_f.stat().st_mtime))
        out.append({"slug": d.name, "customer": customer or d.name, "org": org, "planned": planned,
                    "has_answers": req_f.exists()})
    return jsonify({"ok": True, "demos": sorted(out, key=lambda x: x["planned"], reverse=True)})


@app.route("/api/rev-intel/request/<slug>")
def rev_intel_load(slug):
    d = _revintel_dir(slug)
    req = d / "rev_intel_request.json"
    report = {}
    for name in ("inspect", "story_stats"):
        f = d / "out" / f"{name}.json"
        if f.exists():
            report[name] = json.loads(f.read_text())
    for name in ("draft_notes",):
        f = d / "out" / f"{name}.json"
        if f.exists():
            report[name] = json.loads(f.read_text())
    has_config = any((d / n).exists() for n in ("config.py", "config.json")) or bool(list(d.glob("*_config.py")))
    review = _rev_intel_review(d, report.get("inspect"))
    return jsonify({"ok": True, "request": json.loads(req.read_text()) if req.exists() else None,
                    "report": report, "has_config": has_config, "review": review,
                    "walkthrough": (d / f"{slug}_demo_walkthrough.html").exists()})


def _rev_intel_review(d, inspect):
    """Human-readable summary of a drafted config.json for the review panel, plus EAM wizard answers."""
    cfg_path = d / "config.json"
    if not cfg_path.exists():
        return None
    cfg = json.loads(cfg_path.read_text())
    if "SEGMENTS" not in cfg:
        return None
    users = {u["id"]: u["name"] for u in ((inspect or {}).get("org_facts") or {}).get("users", [])}
    names = {k: users.get(v, v) for k, v in (cfg.get("USERS") or {}).items()}
    names.update({u[0]: f"{u[1]} {u[2]} (new)" for u in cfg.get("NEW_USERS", [])})
    def role(m):
        return "culprit" if m >= 1.5 else "counter-trend" if m < 0 else "flat" if m < 0.5 else "moderate"
    segments = [{"segment": k, "region": v.get("region"), "owner": names.get(v.get("owner"), v.get("owner")),
                 "story": role(v.get("mult", 1)), "mult": v.get("mult")} for k, v in cfg["SEGMENTS"].items()]
    leads = [{"lead": names.get(k, k), "reps": [names.get(r, r) for r in reps]} for k, reps in (cfg.get("LEADS") or {}).items()]
    products = [{"key": k, "label": v.get("label"), "list": v.get("list"), "exists": bool(v.get("pbe")),
                 "core": k == cfg.get("CORE_PRODUCT"), "dropped": k == cfg.get("CHURN_PRODUCT"),
                 "new": k in (cfg.get("LAUNCHED_PRODUCTS") or {})} for k, v in (cfg.get("PRODUCTS") or {}).items()]
    eam = None
    for a in (inspect or {}).get("apps", []):
        if a.get("eam_filters"):
            opp_rts = set(a["eam_filters"].get("OpptyRecordType") or [])
            renewal_rt = cfg.get("RENEWAL_RECORD_TYPE", "Renewal")
            eam = {"current": a["eam_filters"],
                   "needed": {"Opportunity record types": sorted(opp_rts | {renewal_rt}),
                              "Account record types": [cfg.get("POOL_RECORD_TYPE", "Business_Account")]},
                   "changes_needed": renewal_rt not in opp_rts or
                   (a["eam_filters"].get("AcctRecordType") or []) != [cfg.get("POOL_RECORD_TYPE", "Business_Account")]}
    return {"customer": cfg.get("CUSTOMER_LABEL"), "leader": names.get(cfg.get("SALES_LEADER"), cfg.get("SALES_LEADER")),
            "segments": segments, "leads": leads, "products": products, "pool_size": len(json.loads((d / "pool_seed.json").read_text()))
            if (d / "pool_seed.json").exists() else 0, "eam": eam, "status": cfg.get("_status")}


@app.route("/api/rev-intel/save", methods=["POST"])
def rev_intel_save():
    """Save the Q&A answers; create a minimal config.json (org only) so Inspect can run."""
    data = request.get_json() or {}
    try:
        d = _revintel_dir(data.get("slug"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    d.mkdir(parents=True, exist_ok=True)
    (d / "rev_intel_request.json").write_text(json.dumps(data, indent=1))
    has_config = any((d / n).exists() for n in ("config.py", "config.json")) or bool(list(d.glob("*_config.py")))
    if not has_config and data.get("org_alias"):
        (d / "config.json").write_text(json.dumps({"ORG_ALIAS": data["org_alias"], "POOL_PREFIX": "AIO-POOL",
                                                   "_status": "draft — /update-rev-intel fills in the rest"}, indent=1))
    return jsonify({"ok": True, "path": str(d / "rev_intel_request.json")})


@app.route("/api/rev-intel/run", methods=["POST"])
def rev_intel_run():
    """Run one revintel command in the background; stream its output on /api/build/progress/<id>."""
    import subprocess
    import uuid as _uuid
    data = request.get_json() or {}
    action = data.get("action")
    if action in REVINTEL_WRITES and not data.get("confirmed"):
        return jsonify({"ok": False, "error": "This step writes to the org — confirm first."}), 400
    if action in ("build-all", "move-all") and not data.get("confirmed"):
        return jsonify({"ok": False, "error": "This writes to the org — confirm first."}), 400
    if action not in REVINTEL_SAFE and action not in REVINTEL_WRITES and action not in ("build-all", "move-all", "draft-feedback"):
        return jsonify({"ok": False, "error": f"Unknown action {action!r}"}), 400
    try:
        d = _revintel_dir(data.get("slug"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    if action == "build-all":
        steps = REVINTEL_BUILD_ALL
    elif action == "move-all":
        steps = REVINTEL_MOVE_ALL
    elif action == "draft-feedback":
        fb = (data.get("feedback") or "").strip()
        if not fb:
            return jsonify({"ok": False, "error": "Describe the changes you want."}), 400
        steps = [["draft", "--feedback", fb]]
    else:
        steps = [(REVINTEL_SAFE.get(action) or REVINTEL_WRITES.get(action)) or [action]]
    job_id = f"revintel_{_uuid.uuid4().hex[:8]}"
    progress_queues[job_id] = ProgressChannel()
    _prune_channels(progress_queues)

    def _run():
        for i, args in enumerate(steps, 1):
            shown = ["python3 -m revintel", f"demos/{d.name}"] + [a if len(a) < 60 else a[:57] + "…" for a in args]
            label = f"[{i}/{len(steps)}] " if len(steps) > 1 else ""
            send_progress(job_id, "start", label + "$ " + " ".join(shown))
            try:
                p = subprocess.Popen([sys.executable, "-u", "-m", "revintel", str(d)] + args, cwd=str(PROJECT_ROOT),
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
                for line in p.stdout:
                    send_progress(job_id, "log", line.rstrip())
                p.wait()
            except Exception as e:
                send_progress(job_id, "error", str(e))
                return
            if p.returncode != 0:
                send_progress(job_id, "error", f"{' '.join(args[:2])} failed (exit {p.returncode}) — see the log above. "
                                               "Fix it and run again; finished steps are skipped.")
                return
        send_progress(job_id, "done", f"{action} finished", 100)

    _start_job("Update Rev Intel", _run)
    return jsonify({"ok": True, "build_id": job_id})


REVINTEL_RESEARCH = {}   # job id -> suggested answers, read once by the page


@app.route("/api/rev-intel/research", methods=["POST"])
def rev_intel_research():
    """Research the customer and suggest answers for the Q&A (read-only; no org or demo folder needed)."""
    import uuid as _uuid
    data = request.get_json() or {}
    if not (data.get("customer") or "").strip():
        return jsonify({"ok": False, "error": "Enter the customer name first."}), 400
    job_id = f"riresearch_{_uuid.uuid4().hex[:8]}"
    progress_queues[job_id] = ProgressChannel()
    _prune_channels(progress_queues)

    def _run():
        from revintel import research
        try:
            REVINTEL_RESEARCH[job_id] = research.run(data, lambda m: send_progress(job_id, "log", m))
        except (SystemExit, Exception) as e:
            send_progress(job_id, "error", f"Research failed: {e}")
            return
        send_progress(job_id, "done", "Research finished — suggested answers filled in", 100)

    _start_job("Rev Intel research", _run)
    return jsonify({"ok": True, "build_id": job_id})


@app.route("/api/rev-intel/research/<job_id>")
def rev_intel_research_result(job_id):
    res = REVINTEL_RESEARCH.pop(job_id, None)
    return jsonify({"ok": res is not None, "result": res})


@app.route("/api/build/progress/<build_id>")
def build_progress(build_id):
    """SSE endpoint streaming build progress."""
    # A fresh page load replays the job from the start; EventSource's own reconnect sends
    # Last-Event-ID and resumes after the last event it saw.
    try:
        cursor = int(request.headers.get("Last-Event-ID", "-1")) + 1
    except ValueError:
        cursor = 0
    channel = progress_queues.get(build_id)

    def stream():
        nonlocal cursor
        if not channel:
            yield f"data: {json.dumps({'stage': 'error', 'message': 'Unknown build', 'pct': -1})}\n\n"
            return
        while True:
            events, cursor = channel.read_from(cursor, timeout=30)
            if not events:
                if channel.finished:
                    return
                yield f"data: {json.dumps({'stage': 'heartbeat', 'message': '', 'pct': -1})}\n\n"
                continue
            for idx, msg in events:
                yield f"id: {idx}\ndata: {json.dumps(msg)}\n\n"
                if msg.get("stage") in ("done", "error"):
                    return

    return Response(stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------------------
# Chat bot (Claude API)
# ---------------------------------------------------------------------------

def _get_chat_config():
    """Resolve chat API credentials. Returns dict with mode + params, or None.
    Order and sources live in claude_credentials.py (Claude Code settings are read automatically)."""
    from claude_credentials import resolve
    return resolve()


def _assistant_jobs(job_id=None):
    """Recent jobs for the assistant: Build Demo / Rev Intel progress and Sales Insights runs."""
    jobs = {k: {"kind": "build" if k.startswith("build") else k.split("_")[0], **v} for k, v in JOB_LOG.items()}
    for k, j in SI_JOBS.items():
        jobs[k] = {"kind": f"sales insights {j['action']} ({j['profile']})", "state": j["state"], "lines": j["lines"],
                   "started": ""}
    if not jobs:
        return "No jobs have run since the Web UI server started."
    if job_id:
        j = jobs.get(job_id)
        if not j:
            return f"No job {job_id}. Known: {', '.join(jobs)}"
        return f"{job_id} ({j['kind']}, {j['state']})\n" + "\n".join(j["lines"][-200:])
    return "\n".join(f"{k}: {j['kind']}, {j['state']}, {len(j['lines'])} lines; last: {(j['lines'] or [''])[-1][:200]}"
                     for k, j in reversed(list(jobs.items())))


def _assistant_connections():
    from connections import load_full_config
    full = load_full_config()
    rows = []
    for key, p in full.get("profiles", {}).items():
        sf, tc = p.get("salesforce", {}), p.get("tableau", {})
        org = (p.get("_token_cache") or {}).get("instance_url") or sf.get("sf_login_url", "")
        rows.append(f"{key} ({p.get('label', key)}): "
                    + (f"Salesforce {org}{' [active]' if key == full.get('active_salesforce') else ''}"
                       f"{', Data Cloud connector ' + sf['ingestion_connector_name'] if sf.get('ingestion_connector_name') else ''}"
                       if sf.get("refresh_token") else "no Salesforce")
                    + " | " + (f"Tableau Cloud {tc.get('server_url', '')} site {tc.get('site_name', '')}"
                               f"{' [active]' if key == full.get('active_tableau_cloud') else ''}"
                               if tc.get("pat_secret") else "no Tableau Cloud"))
    return "\n".join(rows) or "No connections saved yet."


def _assistant_summary():
    try:
        from connections import load_full_config
        full = load_full_config()
        prof = full.get("profiles", {})
        sf = prof.get(full.get("active_salesforce") or "", {})
        tc = prof.get(full.get("active_tableau_cloud") or "", {})
        sf_org = (sf.get("_token_cache") or {}).get("instance_url") or (sf.get("salesforce") or {}).get("sf_login_url")
        return (f"Active Salesforce connection: {sf.get('label', 'none')}{' (' + sf_org + ')' if sf_org else ''}. "
                f"Active Tableau Cloud connection: {tc.get('label', 'none')}. "
                f"{len(prof)} saved connections; use list_connections for details.")
    except Exception:
        return "Connections: use list_connections."


@app.route("/api/chat", methods=["POST"])
def chat():
    """Stream the assistant's answer (status lines while it reads docs and logs, then the text)."""
    import assistant
    cfg = _get_chat_config()
    if not cfg:
        return jsonify({"ok": False, "error": "Claude isn't connected yet. "
                        "Open Setup → AI Configuration to connect it."}), 400
    data = request.get_json(silent=True) or {}
    messages = data.get("messages", [])
    if not messages:
        return jsonify({"ok": False, "error": "No messages provided"}), 400
    providers = {"jobs": _assistant_jobs, "connections": _assistant_connections, "summary": _assistant_summary}

    def stream():
        try:
            for event in assistant.chat(cfg, messages, data.get("page_context", {}), providers):
                yield f"data: {json.dumps(event)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'text': str(e)[:300]})}\n\n"

    return Response(stream(), mimetype="text/event-stream")


@app.route("/api/chat/status", methods=["GET"])
def chat_status():
    """Check if chat is available, where the credentials come from, and the model choice (no secrets)."""
    from claude_credentials import describe
    import claude_model
    return jsonify({**describe(_get_chat_config()), "model": claude_model.current()})


@app.route("/api/chat/test", methods=["POST"])
def chat_test():
    """Send one tiny request with the credentials and model AIO would use."""
    from claude_credentials import describe, test
    import claude_model
    cfg = _get_chat_config()
    if not cfg:
        return jsonify({"ok": False, "error": "No Claude credentials found."})
    # Every model AIO's tasks use: a credential can work for Haiku (story) and be refused for Opus
    # (data apps, Rev Intel), so testing one model passed keys the big steps then failed on
    models = list(dict.fromkeys(claude_model.pick(t) for t in claude_model.DEFAULTS))
    ok, msg = True, "Claude responded."
    for m in models:
        ok, msg = test(cfg, m)
        if not ok:
            msg = f"{m}: {msg}"
            break
    if ok and len(models) > 1:
        msg = f"Claude responded ({', '.join(models)})."
    return jsonify({"ok": ok, "message": msg, **describe(cfg)})


@app.route("/api/chat/use-claude-code", methods=["POST"])
@_config_txn
def chat_use_claude_code():
    """Drop the "use my own key" preference so Claude Code's credentials are used again."""
    from connections import load_full_config, save_full_config
    from claude_credentials import describe
    full = load_full_config()
    full.pop("ai_preference", None)
    save_full_config(full)
    return jsonify({"ok": True, **describe(_get_chat_config())})


@app.route("/api/chat/remove-key", methods=["POST"])
@_config_txn
def chat_remove_key():
    """Delete the saved API key / gateway token, so AIO falls back to Claude Code's credentials (if any)."""
    from connections import load_full_config, save_full_config
    from claude_credentials import describe
    full = load_full_config()
    for k in ("anthropic", "bedrock", "ai_preference"):
        full.pop(k, None)
    save_full_config(full)
    return jsonify({"ok": True, **describe(_get_chat_config())})


@app.route("/api/chat/save-key", methods=["POST"])
@_config_txn
def chat_save_key():
    """Save AI chat credentials to config.json (global, not per-profile)."""
    try:
        from connections import load_full_config, save_full_config
        data = request.get_json(silent=True) or {}
        full = load_full_config()

        mode = data.get("mode", "anthropic")
        if mode == "bedrock":
            base_url = data.get("base_url", "").strip()
            auth_token = data.get("auth_token", "").strip()
            if not base_url or not auth_token:
                return jsonify({"ok": False, "error": "Both Gateway URL and Auth Token are required"})
            full["bedrock"] = {"base_url": base_url, "auth_token": auth_token}
            full.pop("anthropic", None)
            full["ai_preference"] = "saved"   # an explicit choice beats Claude Code's credentials
        else:
            api_key = data.get("api_key", "").strip()
            if not api_key:
                return jsonify({"ok": False, "error": "No API key provided"})
            from claude_credentials import is_subscription_token, SUBSCRIPTION_TOKEN_MSG
            if is_subscription_token(api_key):
                return jsonify({"ok": False, "error": SUBSCRIPTION_TOKEN_MSG})
            full.setdefault("anthropic", {})["api_key"] = api_key
            full.pop("bedrock", None)
            full["ai_preference"] = "saved"   # an explicit choice beats Claude Code's credentials

        save_full_config(full)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/chat/save-model", methods=["POST"])
@_config_txn
def chat_save_model():
    """Save (or clear) the model override in config.json. Empty value means "recommended per task"."""
    import claude_model
    from connections import load_full_config, save_full_config
    data = request.get_json(silent=True) or {}
    model = (data.get("model") or "").strip()
    if model and model not in {c["id"] for c in claude_model.CHOICES if c["id"]}:
        return jsonify({"ok": False, "error": "Unknown model"})
    full = load_full_config()
    if model:
        full["anthropic_model"] = model
    else:
        full.pop("anthropic_model", None)
    save_full_config(full)
    return jsonify({"ok": True, "model": claude_model.current(full)})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_changelog(limit=5) -> list:
    """Parse CHANGELOG.md into a list of {date, title, bullets} dicts."""
    changelog_path = PROJECT_ROOT / "CHANGELOG.md"
    if not changelog_path.exists():
        return []

    import re
    entries = []
    current = None
    for line in changelog_path.read_text().splitlines():
        heading = re.match(r'^## (\d{4}-\d{2}-\d{2}) — (.+)$', line)
        if heading:
            if current:
                entries.append(current)
                if len(entries) >= limit:
                    break
            current = {"date": heading.group(1), "title": heading.group(2), "bullets": []}
            continue
        if current and line.startswith("- **"):
            bullet = re.sub(r'\*\*([^*]+)\*\*', r'\1', line.lstrip("- "))
            bullet = bullet.split(":")[0] if ":" in bullet else bullet
            if len(bullet) > 80:
                bullet = bullet[:77] + "..."
            current["bullets"].append(bullet)

    if current and len(entries) < limit:
        entries.append(current)
    return entries


def _load_config() -> dict:
    """Load the active profile as a flat {tableau, salesforce} dict for templates."""
    try:
        from connections import load_config
        return load_config()
    except Exception:
        if CONFIG_PATH.exists():
            try:
                raw = json.loads(CONFIG_PATH.read_text())
                if "profiles" in raw:
                    key = raw.get("active_profile")
                    if key and key in raw["profiles"]:
                        return raw["profiles"][key]
                return raw
            except json.JSONDecodeError:
                pass
        return {}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _windows_utf8_relaunch():
    """On Windows, run the server in Python's UTF-8 mode (as a child; see the os.exec pitfall).

    Windows Python reads and writes files as cp1252 unless told otherwise, and AIO's files (CHANGELOG,
    stories, walkthroughs) are UTF-8: the home page failed with "'charmap' codec can't decode byte 0x90"
    (2026-12-08, first Windows install). PYTHONUTF8=1 also reaches every build/job subprocess and a restart."""
    if os.name != "nt" or sys.flags.utf8_mode:
        return
    env = dict(os.environ, PYTHONUTF8="1")
    try:
        code = subprocess.call([sys.executable, "-X", "utf8", os.path.abspath(__file__), *sys.argv[1:]], env=env)
    except KeyboardInterrupt:
        code = 0
    sys.exit(code)


if __name__ == "__main__":
    _windows_utf8_relaunch()
    port = int(os.environ.get("AIO_PORT", 5100))
    try:
        from connections import secure_config_file
        secure_config_file()
    except Exception:
        pass
    print(f"\n  AIO Analytics Builder")
    print(f"  http://localhost:{port}\n")
    if not os.environ.get("WERKZEUG_RUN_MAIN") and not os.environ.get("AIO_RESTARTED"):
        webbrowser.open(f"http://localhost:{port}")
    # The Werkzeug debugger is an interactive console; only for development (AIO_DEBUG=1)
    app.run(host="127.0.0.1", port=port, debug=os.environ.get("AIO_DEBUG") == "1", use_reloader=False)
