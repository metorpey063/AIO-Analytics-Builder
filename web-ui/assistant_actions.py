"""What the assistant may do besides read: a fixed list of repair actions, each run only after the user confirms.

The model can only *propose* an action (`propose`). The proposal is checked here (known action, valid demo,
allowed arguments) and shown in the chat as a card saying what will happen and what it touches. Nothing runs
until the user clicks Confirm, which calls `confirm(id)`: a single-use id the page got from the proposal.
Every action wraps something the Web UI already does (the My Demos buttons, a build, an update), through the
same endpoints, so it behaves as the button does. There is no shell, no file write outside one demo's
checkpoint (backed up first), no credentials and no code changes.
"""

import json
import re
import secrets
import shutil
import time
from pathlib import Path

PENDING = {}                 # id -> proposal (kept in memory; a restart drops them)
EXPIRES = 15 * 60
CHECKPOINT_PHASES = ("ingest_done", "streams_done", "sdm_done", "metrics_done", "sdm_enhanced", "viz_done", "dash_done",
                     "pulse_insights_done", "data_app_next_done", "data_app_cloud_done", "walkthrough_shots")
NEEDS_NO_BUILD = {"clean_rebuild", "resume_build", "remove_demo_assets", "remove_data_app", "reset_phases", "retry_pulse_insights",
                  "update_aio", "restart_server"}


def _slug(args, ctx):
    slug = (args or {}).get("slug", "")
    if not re.fullmatch(r"[a-z0-9_]{2,80}", slug) or not (Path(ctx.demos_dir) / slug / f"{slug}_checkpoint.json").exists():
        raise ValueError(f"There is no built demo called '{slug}'.")
    return slug


def _cp(slug, ctx):
    return json.loads((Path(ctx.demos_dir) / slug / f"{slug}_checkpoint.json").read_text())


def _post(ctx, path, payload=None):
    code, body = ctx.post(path, payload)
    ok = bool(body.get("ok", code < 400)) if isinstance(body, dict) else code < 400
    return ok, body


def _summary(body):
    if not isinstance(body, dict):
        return str(body)[:300]
    for k in ("error", "message", "output"):
        if body.get(k):
            return str(body[k])[:400]
    return ", ".join(f"{k}: {v}" for k, v in body.items() if k not in ("ok", "log") and not isinstance(v, (dict, list)))[:300] or "done"


# ---- the actions: (label, describe(args, ctx) -> (what, touches), run(args, ctx) -> (ok, text)) -----------------

def _simple_retry(path_suffix, label, what, touches):
    def describe(args, ctx):
        return what, touches
    def run(args, ctx):
        ok, body = _post(ctx, f"/api/demos/{args['slug']}/{path_suffix}")
        return ok, _summary(body)
    return label, describe, run


def _rebuild(fresh):
    def describe(args, ctx):
        cp = _cp(args["slug"], ctx)
        if fresh:
            gone = _cleanup_lines(args["slug"], cp)
            return ("Removes everything this demo built (" + (", ".join(gone) or "nothing tracked") + "), then rebuilds it from the "
                    "saved story and inputs. The rebuild takes as long as the original build."), \
                   ["Salesforce org / Tableau site: deletes what the checkpoints list", "Local: the demo's checkpoint is reset (story and inputs kept)"]
        return ("Runs the build again with the saved story and inputs, resuming from the checkpoint. Finished phases are skipped."), \
               ["Salesforce org / Tableau site: creates what's missing"]
    def run(args, ctx):
        cfg = ctx.rebuild_config(args["slug"])
        if not cfg:
            return False, "This demo has no saved story to rebuild from. Use the Build page."
        ok, body = _post(ctx, "/api/build/start", {**cfg["inputs"], "story_config": cfg["story_config"], "fresh_rebuild": fresh})
        return ok, ("Build started. Follow it on the Build page; ask me to check the build when it finishes." if ok else _summary(body))
    return ("Clean rebuild" if fresh else "Resume the build"), describe, run


def _cleanup_lines(slug, cp):
    import demo_cleanup
    return demo_cleanup.cleanup_preview(slug, cp)


def _remove_assets_run(args, ctx):
    import demo_cleanup
    slug = args["slug"]
    cp = _cp(slug, ctx)
    _backup(slug, ctx)
    lines = demo_cleanup.remove_everything(slug, cp)
    fresh = demo_cleanup.fresh_checkpoint(cp)
    (Path(ctx.demos_dir) / slug / f"{slug}_checkpoint.json").write_text(json.dumps(fresh, indent=2))
    return True, "Removed. " + "; ".join(lines)[:600]


def _remove_assets_describe(args, ctx):
    gone = _cleanup_lines(args["slug"], _cp(args["slug"], ctx))
    return ("Deletes everything this demo built (" + (", ".join(gone) or "nothing tracked") + "). The story and inputs stay, so it can be "
            "rebuilt later."), ["Salesforce org / Tableau site: deletes what the checkpoints list", "Local: the checkpoint is reset"]


def _remove_app_describe(args, ctx):
    p = args.get("platform")
    if p not in ("next", "cloud"):
        raise ValueError("platform must be 'next' or 'cloud'")
    return f"Deletes this demo's {'Tableau Next' if p == 'next' else 'Tableau Cloud'} data app. Nothing else is touched.", \
           [f"{'Salesforce org' if p == 'next' else 'Tableau site'}: the data app"]


def _remove_app_run(args, ctx):
    import demo_cleanup
    lines = demo_cleanup.remove_data_apps(args["slug"], platforms=(args["platform"],))
    return True, "; ".join(lines) or "No data app was recorded for that platform."


def _reset_describe(args, ctx):
    phases = args.get("phases") or []
    bad = [p for p in phases if p not in CHECKPOINT_PHASES]
    if not phases or bad:
        raise ValueError(f"phases must be some of: {', '.join(CHECKPOINT_PHASES)}" + (f" (not {bad})" if bad else ""))
    return (f"Marks these phases as not done in the checkpoint ({', '.join(phases)}) so the next build run does them again. Nothing is "
            "deleted in the org, and the checkpoint is backed up first."), ["Local: this demo's checkpoint only"]


def _reset_run(args, ctx):
    slug = args["slug"]
    cp = _cp(slug, ctx)
    backup = _backup(slug, ctx)
    for p in args["phases"]:
        cp.pop(p, None)
        if p == "ingest_done":
            for k in ("ingest_state", "ingest_job_id", "ingest_job_pending"):
                cp.pop(k, None)
    (Path(ctx.demos_dir) / slug / f"{slug}_checkpoint.json").write_text(json.dumps(cp, indent=2))
    return True, f"Reset {', '.join(args['phases'])}. Backup: {backup.name}. Run the build again (Resume the build) to redo them."


def _backup(slug, ctx):
    d = Path(ctx.demos_dir) / slug
    dest = d / f"{slug}_checkpoint.json.bak-{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.copy2(d / f"{slug}_checkpoint.json", dest)
    return dest


ACTIONS = {
    "retry_concierge": (*_simple_retry("concierge", "Retry Concierge answers",
        "Asks the demo's Concierge questions again and updates its walkthrough. Read-only in the org.",
        ["Salesforce org: reads (Concierge queries)", "Local: the demo's walkthrough"]), False),
    "retry_pulse_insights": (*_simple_retry("pulse-insights", "Retry Pulse AI answers",
        "Asks Pulse's AI the walkthrough questions again and updates the walkthrough. It signs in with the Tableau PAT, which ends any "
        "other session on that PAT.", ["Tableau site: reads (signs in with the PAT)", "Local: the demo's walkthrough"]), False),
    "retake_pictures": (*_simple_retry("pictures", "Retake the walkthrough pictures",
        "Takes the dashboard and workbook pictures again and updates the walkthrough. Read-only in the org and site.",
        ["Salesforce org / Tableau site: reads", "Local: the demo's walkthrough"]), False),
    "resume_build": (*_rebuild(False), True),
    "clean_rebuild": (*_rebuild(True), True),
    "remove_demo_assets": ("Remove the demo's assets", _remove_assets_describe, _remove_assets_run, True),
    "remove_data_app": ("Remove a data app", _remove_app_describe, _remove_app_run, True),
    "reset_phases": ("Mark build phases as not done", _reset_describe, _reset_run, False),
}
ACTION_HELP = {
    "retry_concierge": "slug", "retry_pulse_insights": "slug", "retake_pictures": "slug", "resume_build": "slug",
    "clean_rebuild": "slug (removes the demo's existing assets first)", "remove_demo_assets": "slug",
    "remove_data_app": "slug, platform ('next'|'cloud')", "reset_phases": f"slug, phases (some of {', '.join(CHECKPOINT_PHASES)})",
}
# actions that act on AIO itself rather than a demo
GLOBAL = {
    "update_aio": ("Update AIO", "Updates AIO to the latest version on GitHub (your connections and demos are kept) and restarts the "
                   "Web UI. A running build or job would be stopped, so it refuses while one runs.", ["Local: AIO's own files, then a restart"],
                   lambda ctx: _post(ctx, "/api/update")),
    "restart_server": ("Restart the Web UI", "Restarts the AIO Web UI so code on disk is loaded. Refuses while a build or job is running.",
                       ["Local: the Web UI server"], lambda ctx: _post(ctx, "/api/restart")),
}


def propose(action, args, reason, ctx):
    """Check a proposal and keep it for the user's click. Returns the card dict, or raises ValueError (back to the model)."""
    _expire()
    args = dict(args or {})
    if action in GLOBAL:
        label, what, touches, _ = GLOBAL[action]
    elif action in ACTIONS:
        label, describe, _, _ = ACTIONS[action]
        args["slug"] = _slug(args, ctx)
        what, touches = describe(args, ctx)
    else:
        raise ValueError(f"Unknown action '{action}'. Available: {', '.join(list(ACTIONS) + list(GLOBAL))}")
    busy = ctx.running_jobs()
    if busy and action in NEEDS_NO_BUILD | {k for k, v in ACTIONS.items() if v[3]}:
        raise ValueError(f"A job is running ({', '.join(busy)[:120]}). Propose this when it has finished.")
    pid = secrets.token_urlsafe(16)
    PENDING[pid] = {"id": pid, "action": action, "args": args, "label": label, "what": what, "touches": touches,
                    "reason": (reason or "")[:300], "state": "waiting", "created": time.time(), "result": ""}
    return card(PENDING[pid])


def card(p):
    return {k: p[k] for k in ("id", "action", "args", "label", "what", "touches", "reason", "state", "result")}


def _expire():
    for k in [k for k, p in PENDING.items() if time.time() - p["created"] > EXPIRES and p["state"] == "waiting"]:
        PENDING.pop(k, None)


def confirm(pid, ctx):
    """The user clicked Confirm. Runs the action once (long ones on a job thread; poll `status`)."""
    p = PENDING.get(pid)
    if not p or p["state"] != "waiting" or time.time() - p["created"] > EXPIRES:
        raise ValueError("That action is no longer waiting (it ran, was cancelled or expired). Ask me to propose it again.")
    busy = ctx.running_jobs()
    if busy and (p["action"] in NEEDS_NO_BUILD or ACTIONS.get(p["action"], (0, 0, 0, False))[3]):
        raise ValueError(f"A job started since this was proposed ({', '.join(busy)[:120]}). Try again when it has finished.")
    p["state"] = "running"

    def work():
        try:
            if p["action"] in GLOBAL:
                ok, body = GLOBAL[p["action"]][3](ctx)
                if isinstance(body, dict) and body.get("busy"):
                    ok, text = False, f"Not done: a job is running ({', '.join(body['busy'])[:120]})."
                else:
                    text = _summary(body)
            else:
                ok, text = ACTIONS[p["action"]][2](p["args"], ctx)
            p["state"], p["result"] = ("done" if ok else "failed"), text
        except Exception as e:
            p["state"], p["result"] = "failed", f"{type(e).__name__}: {str(e)[:300]}"

    if p["action"] in GLOBAL:
        work()          # restart/update check for running jobs themselves: not from inside a job thread
    else:
        ctx.start_job(f"assistant {p['action']}", work)
    return card(p)


def cancel(pid):
    p = PENDING.get(pid)
    if p and p["state"] == "waiting":
        p["state"] = "cancelled"
    return card(p) if p else None


def status(pid):
    p = PENDING.get(pid)
    return card(p) if p else None
