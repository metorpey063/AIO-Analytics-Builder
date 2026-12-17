"""Facts about a demo build for the assistant, computed instead of guessed.

`diagnose_build(slug)` reads only the demo's checkpoint and logs and lists what the build did, what it
didn't, and the findings those facts point to (a very large table, a load still running when later steps
read the data, a failed capture, a build that stopped). `check_demo_in_org(slug)` then asks the org,
read-only: the ingest job, the table's row count against what the build sent, and whether the assets the
checkpoint lists still exist. `check_environment()` covers AIO itself.

Nothing here writes, and nothing returns a credential. The Salesforce token comes from the connection the
demo was built in (never the active one) and never opens a browser login.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMOS = ROOT / "demos"
LARGE_ROWS = 100_000

# checkpoint flag -> what it means, in build order
PHASES = [
    ("csv_done", "CSV written"), ("streams_done", "Data stream created"), ("ingest_done", "Rows sent to Data Cloud"),
    ("sdm_done", "Semantic model"), ("metrics_done", "Metrics"), ("sdm_enhanced", "Model descriptions and business preferences"),
    ("viz_done", "Visualizations"), ("dash_done", "Dashboard"), ("pulse_done", "Pulse metrics and workbook"),
    ("pulse_insights_done", "Pulse AI answers captured"), ("data_app_next_done", "Tableau Next data app"),
    ("data_app_cloud_done", "Tableau Cloud data app"),
]
PROBLEM_LINE = re.compile(r"(⚠|✗|\bfail|\berror\b|\bwarn|timed? ?out|504|still (loading|running|processing)|no answer|gave no)", re.I)


def _demo_dir(slug, demos_dir=DEMOS):
    if not re.fullmatch(r"[a-z0-9_]{2,80}", slug or ""):
        raise ValueError("Demo folder names are lowercase letters, numbers and underscores")
    d = Path(demos_dir) / slug
    if not d.is_dir():
        raise ValueError(f"No demo folder {slug}")
    return d


def _load(path):
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return {}


def expected_rows(story, advanced):
    """Rows the generator makes: dimension combinations x 2 entities x dates (generate_data's rule)."""
    from datetime import date
    dims = story.get("dimensions") or []
    values = story.get("dimension_values") or {}
    combos = 1
    for d in dims:
        combos *= max(1, len(values.get(d) or []))
    grain = (advanced or {}).get("grain", "monthly")
    months = int((advanced or {}).get("history_months", 24) or 24)
    per_month = {"daily": 30.4, "weekly": 4.35, "monthly": 1}.get(grain, 1)
    dates = int(months * per_month) + 1
    return combos * 2 * dates, grain, combos


def _log_facts(log_path):
    if not log_path.exists():
        return None
    lines = log_path.read_text(errors="replace").splitlines()
    problems = [l.strip()[:240] for l in lines if PROBLEM_LINE.search(l)]
    return {"lines": len(lines), "last": (lines[-1].strip()[:240] if lines else ""),
            "complete": any("Build complete" in l for l in lines),
            "generated": next((l.strip() for l in lines if "Generated" in l and "rows" in l), ""),
            "problems": problems[-15:]}


def diagnose_build(slug, demos_dir=DEMOS):
    d = _demo_dir(slug, demos_dir)
    cp = _load(d / f"{slug}_checkpoint.json")
    if not cp:
        return f"{slug} has no build checkpoint (never built, or built before checkpoints). Files: " + \
               ", ".join(sorted(f.name for f in d.iterdir())[:20])
    out, findings = [], []
    inputs = cp.get("_build_inputs") or {}
    story = cp.get("story_config") or {}
    outputs = {k for k, v in (cp.get("_outputs") or {}).items() if v}
    out.append(f"Demo {slug}: {cp.get('company', '')}, built {cp.get('build_date', 'unknown')}, "
               f"outputs: {', '.join(sorted(outputs)) or cp.get('build_type', '?')}")
    out.append(f"Connections: Next={cp.get('_next_profile_key')}, Pulse={cp.get('_pulse_profile_key')}")

    # size
    if cp.get("data_app_scenario"):
        # "Describe it" data is event-level (events per day), so dimension combinations don't size it
        est = cp.get("rows_sent") or 0
        out.append(f"Data: event-level (Describe it), {est:,} rows sent")
    elif story.get("metric_config"):
        est, grain, combos = expected_rows(story, inputs.get("advanced"))
        out.append(f"Data: {grain} grain, {combos} dimension combinations -> about {est:,} rows"
                   + (f"; the build sent {cp['rows_sent']:,}" if cp.get("rows_sent") else ""))
    if cp.get("data_app_scenario") or story.get("metric_config"):
        if max(est, cp.get("rows_sent") or 0) > LARGE_ROWS:
            findings.append(f"LARGE DATA SET: about {max(est, cp.get('rows_sent') or 0):,} rows. Loads past the 5-minute wait, "
                            "Pulse indexing takes far longer than its 5-minute wait, Concierge can 504 and a data app's "
                            "queries are slow. Rebuild at weekly or monthly grain (or fewer dimension values).")

    # phases
    done = [label for key, label in PHASES if cp.get(key)]
    todo = [label for key, label in PHASES if not cp.get(key) and _wanted(key, outputs, cp)]
    out.append("Done: " + (", ".join(done) or "nothing"))
    if todo:
        out.append("Not done: " + ", ".join(todo))
    for key in ("template_warning", "data_app_warning"):
        if cp.get(key):
            findings.append(f"BUILD WARNING ({key}): {cp[key]}")

    # ingest
    state = cp.get("ingest_state")
    if cp.get("ingest_done"):
        out.append(f"Ingest: job {cp.get('ingest_job_id', '?')}, last state seen {state or 'unknown'}")
        if state and state != "JobComplete":
            findings.append(f"The data load was '{state}' when last checked. Anything that read the data after that (Concierge, "
                            "the data app, the row check) may have seen an empty or partial table. check_demo_in_org shows the job now.")
    if cp.get("ingest_job_pending"):
        findings.append("A data load job is recorded as still pending. Data Cloud allows one open job per object, so a "
                        "new build may wait for or abort it.")

    # captures
    if ("next" in outputs or cp.get("sdm_api")) and not cp.get("data_app_scenario"):   # Describe it loads data only
        if not cp.get("concierge_results") and not cp.get("concierge_captured"):
            findings.append("No Concierge answers were captured (Retry Concierge on My Demos once the data is loaded).")
    if "pulse" in outputs or cp.get("pulse_def_ids"):
        got = len(cp.get("pulse_discover_results") or [])
        out.append(f"Pulse: {len(cp.get('pulse_def_ids') or [])} metrics, {got} AI answers captured")
        if not got:
            findings.append("Pulse metrics exist but no AI answers were captured. New metrics answer nothing for the first "
                            "few minutes (longer on big data): Retry Pulse insights on My Demos. Don't run it during another "
                            "Pulse build on the same site: it signs in with the PAT and ends the other session.")

    # data apps
    for platform in ("next", "cloud"):
        app = _load(d / f"{slug}_data_app_{platform}.json")
        if app:
            out.append(f"Data app ({platform}): {app.get('app_name') or app.get('title') or app.get('workbook_id')}, "
                       f"revision {app.get('revision', '?')}")
            if platform == "next" and state and state != "JobComplete":
                findings.append("The Next data app was designed and checked while the data was still loading: its queries "
                                "ran on a partial table. After the load finishes, ask the app (step 4 chat) to re-check, "
                                "or rebuild it.")

    # log
    log = _log_facts(d / f"{slug}_build.log")
    if log:
        out.append(f"Build log: {log['lines']} lines; {'finished ("Build complete")' if log['complete'] else 'NO \"Build complete\" line'}; last: {log['last']}")
        if log["generated"]:
            out.append(f"  {log['generated']}")
        if not log["complete"]:
            findings.append("The build log has no 'Build complete' line: the build stopped, is still running, or the server restarted.")
        for l in [x for x in log["problems"] if "✗" in x][-5:]:
            findings.append(f"The build's own check failed: {l}")
        if log["problems"]:
            out.append("Warnings/errors in the log (latest):\n  " + "\n  ".join(log["problems"]))
    else:
        out.append("No build log in the folder.")

    out.append("FINDINGS:\n" + ("\n".join(f"- {f}" for f in findings) if findings else "- Nothing wrong in the checkpoint or log. "
                                "Run check_demo_in_org to compare with the org."))
    return "\n".join(out)


def _wanted(key, outputs, cp):
    if key in ("streams_done", "ingest_done", "sdm_done", "metrics_done", "sdm_enhanced", "viz_done", "dash_done"):
        return "next" in outputs or cp.get("build_type") == "next"
    if key in ("pulse_done", "pulse_insights_done"):
        return "pulse" in outputs or cp.get("build_type") == "pulse"
    if key == "csv_done":
        return "csv" in outputs
    return False


# ---- the org (read-only) ----------------------------------------------------------------------------------

def check_demo_in_org(slug, demos_dir=DEMOS, http=None, connection=None):
    """Compare the checkpoint with the Salesforce org. `http` and `connection` are injectable for tests."""
    import aio_http as req
    http = http or req
    d = _demo_dir(slug, demos_dir)
    cp = _load(d / f"{slug}_checkpoint.json")
    if not cp:
        return f"{slug} has no build checkpoint to check against the org."
    if not (cp.get("stream_name") or cp.get("sdm_api") or cp.get("dash_api")):
        return "This demo has no Tableau Next assets in its checkpoint (Pulse-only or CSV build): nothing to check in the org. " \
               "The Pulse side isn't checked from here (signing in with the PAT would end another session on that site)."
    lines, findings = [], []
    try:
        token, instance, dc_token, dc_domain, headers, dc_headers = (connection or _connect)(cp)
    except Exception as e:
        return f"Couldn't sign in to the org this demo was built in ({str(e)[:240]}). Reconnect it on Connections first."

    def get(url, **kw):
        try:
            return http.get(url, headers=kw.pop("h", headers), timeout=30, **kw)
        except Exception as e:
            return type("R", (), {"ok": False, "status_code": 0, "text": str(e), "json": lambda s: {}})()

    # the load
    job = cp.get("ingest_job_id")
    if job and dc_domain:
        r = get(f"https://{dc_domain}/api/v1/ingest/jobs/{job}", h=dc_headers)
        state = (r.json() or {}).get("state") if r.ok else None
        lines.append(f"Ingest job {job}: {state or 'could not read (' + str(r.status_code) + ')'}")
        if state in ("Failed", "Aborted"):
            findings.append(f"The data load {state.lower()}: the rows never fully loaded. Run the build again (it resumes the load).")
        elif state and state != "JobComplete":
            findings.append(f"The data load is still {state}. Dashboards, metrics and data apps stay empty or partial until it is JobComplete.")

    # the table
    dlo = cp.get("dlo_name")
    if dlo:
        try:
            r = http.post(f"{instance}/services/data/v62.0/ssot/queryv2", headers=headers,
                          json={"sql": f"SELECT COUNT(*) as cnt FROM {dlo}"}, timeout=60)
            if r.ok:
                resp = r.json()
                data = resp.get("data", resp) if isinstance(resp, dict) else resp
                row = data[0] if data else None
                n = int((row.get("cnt", 0) if isinstance(row, dict) else row[0] if isinstance(row, list) and row else 0) or 0)
                sent = cp.get("rows_sent")
                lines.append(f"Table {dlo}: {n:,} rows" + (f" (this build sent {sent:,})" if sent else ""))
                if n == 0:
                    findings.append("The table is empty: the load hasn't landed (or failed). Nothing built on it can show data yet.")
                elif sent and n > sent * 1.05:
                    findings.append(f"STALE ROWS: the table holds {n:,} rows but the build sent {sent:,}. The load updates matching "
                                    "Record IDs and never deletes, so an earlier build's rows are mixed in (a rebuild at a different "
                                    "grain or on another day leaves them). Use a clean rebuild: Existing Demo -> Use with 'Remove the "
                                    "existing assets first'.")
                elif n > LARGE_ROWS:
                    findings.append(f"The table has {n:,} rows, which is large: expect slow loads, Concierge timeouts and a slow data app.")
            else:
                lines.append(f"Row count failed: {r.status_code} {r.text[:160]}")
        except Exception as e:
            lines.append(f"Row count failed: {str(e)[:160]}")

    # assets the checkpoint lists
    def exists(label, path, names):
        gone = [n for n in names if not get(f"{instance}{path.format(n)}").ok]
        if names:
            lines.append(f"{label}: {len(names) - len(gone)}/{len(names)} exist")
        if gone:
            findings.append(f"{label} missing in the org: {', '.join(gone[:6])}. They were deleted, or this is a different org than the build used.")

    exists("Dashboards", "/services/data/v66.0/tableau/dashboards/{}?minorVersion=12", cp.get("all_dash_apis") or [])
    exists("Visualizations", "/services/data/v66.0/tableau/visualizations/{}?minorVersion=12", cp.get("viz_apis") or [])
    exists("Semantic models", "/services/data/v65.0/ssot/semantic/models/{}", [cp["sdm_api"]] if cp.get("sdm_api") else [])
    app = _load(d / f"{slug}_data_app_next.json")
    if app.get("app_name"):   # the server renames the app (AIO_x -> AIO_x_<hash>): look it up by that name
        exists("Next data app", "/services/data/v66.0/tableau/dashboards/{}", [app.get("deployed_name") or app["app_name"]])

    out = "\n".join(lines) or "Nothing to check."
    return out + "\nFINDINGS:\n" + ("\n".join(f"- {f}" for f in findings) if findings else "- The org matches the checkpoint.")


def _connect(cp):
    """(sf_token, sf_instance, dc_token, dc_domain, sf headers, dc headers) for the connection the demo was built in."""
    from connections import get_sf_token, get_dc_token, sf_headers, dc_headers
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from demo_cleanup import demo_connection
    key, config, err = demo_connection(cp, "next")
    if err:
        raise RuntimeError(err)
    token, instance = get_sf_token(config, profile_key=key, allow_browser=False)
    try:
        dc_token, dc_domain = get_dc_token(token, instance)
        dch = dc_headers(dc_token)
    except Exception:
        dc_token = dc_domain = dch = None
    return token, instance, dc_token, dc_domain, sf_headers(token), dch


# ---- AIO itself ------------------------------------------------------------------------------------------

def check_environment():
    lines = []
    try:
        lines.append(f"AIO version {(ROOT / 'VERSION').read_text().strip()}, Python {sys.version.split()[0]}")
    except Exception:
        lines.append(f"Python {sys.version.split()[0]}")
    try:
        sys.path.insert(0, str(ROOT))
        import deps
        miss = deps.missing()
        lines.append("Packages: " + ("all installed" if not miss else f"missing or too old: {', '.join(map(str, miss))[:300]}"))
    except Exception as e:
        lines.append(f"Packages: couldn't check ({str(e)[:120]})")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            lines.append("Browser for pictures: " + ("installed" if Path(p.chromium.executable_path).exists()
                                                    else "NOT installed (walkthrough pictures will fail until deps.py runs)"))
    except Exception as e:
        lines.append(f"Browser for pictures: couldn't check ({str(e)[:120]})")
    try:
        import shutil
        lines.append("Salesforce CLI: " + (shutil.which("sf") or "NOT found (org setup and data app pictures need it)"))
    except Exception:
        pass
    return "\n".join(lines)


# ---- the diagnostics bundle ------------------------------------------------------------------------------

SECRET_KEY = re.compile(r"(secret|token|password|passwd|api[_-]?key|credential|private[_-]?key|refresh|verifier|cookie|authorization|pat_)", re.I)
SECRET_TEXT = [
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"), "[redacted-key]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-~+/=]{12,}", re.I), "Bearer [redacted]"),
    (re.compile(r"00D[A-Za-z0-9]{12,15}![A-Za-z0-9._]{20,}"), "[redacted-session]"),
    (re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), "[redacted-jwt]"),
    (re.compile(r"\b5Aep[A-Za-z0-9._\-]{20,}"), "[redacted-refresh]"),
    (re.compile(r'(?i)("?(?:access_token|refresh_token|client_secret|pat_secret|password)"?\s*[:=]\s*)"?[^"\s,}]+"?'), r'\1"[redacted]"'),
]
MAX_STRING = 5000
LOG_TAIL = 500


def redact_text(text):
    for rx, repl in SECRET_TEXT:
        text = rx.sub(repl, text)
    return text


def redact_obj(obj):
    """Deep copy with secret-named keys blanked, secret-looking text masked and very long strings cut."""
    if isinstance(obj, dict):
        return {k: ("[redacted]" if SECRET_KEY.search(str(k)) and not isinstance(v, (bool, int, float, type(None))) else redact_obj(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, str):
        t = redact_text(obj)
        return t if len(t) <= MAX_STRING else t[:MAX_STRING] + f"…[{len(t) - MAX_STRING} more characters]"
    return obj


def _git(*args):
    import subprocess
    try:
        r = subprocess.run(["git", *args], cwd=str(ROOT), capture_output=True, text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def build_bundle(slug, demos_dir=DEMOS, jobs_text="", connections_text="", live=None):
    """A zip (bytes) an SE can send the maintainer: the diagnosis, the demo's checkpoints and log tails with secrets
    masked, the environment and the recent jobs. `live` is an optional org-check text. Never reads config.json."""
    import io
    import time
    import zipfile
    d = _demo_dir(slug, demos_dir)
    files = {}

    def tail(path, n=LOG_TAIL):
        lines = Path(path).read_text(errors="replace").splitlines()
        return redact_text("\n".join((["…(earlier lines cut)"] if len(lines) > n else []) + lines[-n:]))

    files["diagnosis.txt"] = diagnose_build(slug, demos_dir)
    if live:
        files["org_check.txt"] = live
    files["environment.txt"] = "\n".join([
        check_environment(),
        f"Git: {_git('rev-parse', '--short', 'HEAD') or '?'} on {_git('rev-parse', '--abbrev-ref', 'HEAD') or '?'}"
        f"; behind origin/main by {_git('rev-list', '--count', 'HEAD..origin/main') or '?'} (as of the last fetch)",
        f"Local changes: {len(_git('status', '--porcelain').splitlines())} files"])
    if connections_text:
        files["connections.txt"] = redact_text(connections_text)
    if jobs_text:
        files["recent_jobs.txt"] = redact_text(jobs_text)
    for f in sorted(d.glob("*.json")):
        if f.name.endswith("_checkpoint.json") or "_data_app_" in f.name or f.name in ("obs_checkpoint.json",):
            files[f"demo/{f.name}"] = json.dumps(redact_obj(_load(f)), indent=2)
            # The app's own code, whole: the checkpoint copy is cut at MAX_STRING, and a render crash is
            # usually in the part that reads the data (SNHU, 2026-12-17)
            page = (_load(f).get("app") or {}).get("page") if "_data_app_" in f.name else None
            if isinstance(page, str) and page:
                ext = "tsx" if f.name.endswith("_next.json") else "js"
                files[f"demo/{f.stem}_page.{ext}"] = redact_text(page)
    for f in sorted(d.glob("*.log")):
        files[f"demo/{f.name}"] = tail(f)
    for sub in sorted(p for p in d.iterdir() if p.is_dir()):
        for f in sorted(sub.glob("*.log"))[:5]:
            files[f"demo/{sub.name}/{f.name}"] = tail(f, 200)
    files["README.txt"] = (
        f"AIO diagnostics for demo '{slug}', made {time.strftime('%Y-%m-%d %H:%M')}.\n\n"
        "Contents: diagnosis.txt (computed facts and findings), environment.txt, the demo's checkpoints and log tails, recent jobs.\n"
        "Secrets (tokens, keys, passwords, session ids) are masked and config.json is never read. The files do contain the customer "
        "and demo names, the story and org URLs: look before you send.\n")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(f"{slug}_diagnostics/{name}", text)
    return buf.getvalue()
