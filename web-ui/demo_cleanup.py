"""Removing what a demo built in Tableau Cloud and the Salesforce org, from its checkpoint.

Used by the demo delete and by a clean rebuild (Existing Demo -> Use with "remove the existing assets first").
Only what the checkpoints track is touched: never assets by name.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# What a clean rebuild keeps: the story and the Build page inputs, nothing about what was built
REBUILD_KEEP = ("story_config", "_build_inputs", "story", "company", "_outputs", "_profile_key",
                "_next_profile_key", "_pulse_profile_key")


def demo_connection(cp, output):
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


def delete_remote_assets(cp):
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
            key, config, err = demo_connection(cp, "pulse")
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
            key, config, err = demo_connection(cp, "next")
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


def cleanup_preview(slug, cp):
    """What remove_everything would delete, in words (shown on the assistant's confirm card)."""
    demo_dir = PROJECT_ROOT / "demos" / slug
    n = lambda k: len(cp.get(k) or [])
    out = []
    for platform, label in (("next", "Tableau Next"), ("cloud", "Tableau Cloud")):
        if (demo_dir / f"{slug}_data_app_{platform}.json").exists():
            out.append(f"the {label} data app")
    for key, label in (("all_dash_apis", "dashboard"), ("all_viz_apis", "visualization"), ("all_sdm_apis", "semantic model"),
                       ("all_ws_apis", "workspace"), ("all_stream_names", "data stream (with its rows)"),
                       ("pulse_def_ids", "Pulse metric definition")):
        if n(key):
            out.append(f"{n(key)} {label}{'s' if n(key) != 1 else ''}")
    if cp.get("pulse_project_id"):
        out.append("the Pulse project (datasource and workbook)")
    if cp.get("pulse_group_id"):
        out.append("the Pulse subscription group")
    if cp.get("crm_account_ids") and cp.get("crm_ids_scoped"):
        out.append(f"{len(cp['crm_account_ids'])} CRM Accounts this demo created")
    return out


def remove_data_apps(slug, platforms=("next", "cloud")):
    """Remove the data apps built on this demo (Tableau Next and Tableau Cloud), through the dataapps engine.

    Run before the Next/Pulse assets are deleted: the Next app lives in the demo's workspace. Returns result lines."""
    results = []
    demo_dir = PROJECT_ROOT / "demos" / slug
    for platform, label in (("next", "Tableau Next"), ("cloud", "Tableau Cloud")):
        if platform not in platforms or not (demo_dir / f"{slug}_data_app_{platform}.json").exists():
            continue
        try:
            p = subprocess.run([sys.executable, "-u", "-m", "dataapps", platform, "remove", "--slug", slug],
                               cwd=str(PROJECT_ROOT), capture_output=True, text=True, timeout=300,
                               env=dict(os.environ, AIO_NO_BROWSER_REAUTH="1"))
            out = ((p.stdout or "") + (p.stderr or "")).strip().splitlines()
            results.append(f"{label} data app: " + (out[-1][:200] if out else ("removed" if p.returncode == 0 else "failed")))
        except Exception as e:
            results.append(f"{label} data app: couldn't remove ({str(e)[:150]})")
    return results


def remove_everything(slug, cp):
    """Data apps first, then the build's own assets. Returns result lines."""
    return remove_data_apps(slug) + delete_remote_assets(cp)


def fresh_checkpoint(cp):
    """The checkpoint a clean rebuild starts from: the story and inputs, nothing built."""
    return {k: v for k, v in cp.items() if k in REBUILD_KEEP} | {
        "all_ws_apis": [], "all_sdm_apis": [], "all_viz_apis": [], "all_dash_apis": [], "all_stream_names": []}
