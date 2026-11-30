"""Pictures for a demo's HTML walkthrough: `python3 walkthrough_shots.py <slug>`.

Captures what the build made and saves demos/{slug}/shots/*.jpg|png, recorded as
`walkthrough_shots` {key: path} in the checkpoint; the walkthrough embeds each under its section.
  - next_dashboard  the Tableau Next dashboard, in the org (Salesforce CLI login + Playwright)
  - crma_dashboard  the CRM Analytics dashboard, in the org (same)
  - pulse_workbook  the Tableau workbook published with a Pulse demo (rendered by Tableau Cloud, PAT)
Data apps keep their own pictures (dataapps/); the walkthrough reads them from the app checkpoints.
Pulse metric pages aren't captured: the Pulse UI needs a browser session the PAT can't give.
Read-only everywhere. Needs Playwright for the org captures (`python -m playwright install chromium`).
"""

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
WIDTH = 1440
MAX_HEIGHT = 5000
TALL = 3200   # Next and CRMA dashboards grow to fill the window, so open tall, then crop to the content


def _content_bottom(page):
    """Lowest chart/text on the page. Locators reach into the components' shadow DOM (querySelectorAll doesn't)."""
    bottom = 0
    for sel in ("svg", "canvas", "img"):
        loc = page.locator(sel)
        for i in range(min(loc.count(), 300)):
            try:
                b = loc.nth(i).bounding_box()
            except Exception:
                continue
            if b and b["width"] > 40 and b["height"] > 20:
                bottom = max(bottom, b["y"] + b["height"])
    return int(bottom)


def _cp_path(slug):
    return os.path.join(ROOT, "demos", slug, f"{slug}_checkpoint.json")


def _org_shot(profile, path, out, wait=40, log=print):
    """Open an org page through the CLI login, grow the window to the page's height, save a JPEG."""
    sys.path.insert(0, ROOT)
    from dataapps import embed as E
    from playwright.sync_api import sync_playwright
    res = E._sf(["org", "open", "--target-org", E.cli_alias(profile), "--url-only", "--path", path], timeout=120)
    url = (res.get("result") or {}).get("url", "")
    if "frontdoor" not in url:
        raise RuntimeError(f"no sign-in link from the Salesforce CLI ({res.get('message', 'no URL')})")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(viewport={"width": WIDTH, "height": TALL}, device_scale_factor=1.5).new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=120_000)
        page.wait_for_timeout(wait * 1000)
        text = " ".join(f.evaluate("document.body ? document.body.innerText : ''") for f in page.frames
                        if f.url.startswith("http"))
        if "doesn't exist" in text or "Resource Not Found" in text or "Not Permitted" in text:
            browser.close()
            raise RuntimeError("the page didn't open (deleted, or no access)")
        page.mouse.move(WIDTH - 5, 5)    # no hover tooltip in the picture
        bottom = _content_bottom(page)
        height = min(max(bottom + 40, 900), TALL) if bottom else TALL
        page.screenshot(path=out, type="jpeg", quality=80, clip={"x": 0, "y": 0, "width": WIDTH, "height": height})
        browser.close()


def _pulse_workbook(cp, out):
    """The Pulse demo's workbook dashboard, rendered by Tableau Cloud (no browser)."""
    sys.path.insert(0, ROOT)
    import tableauserverclient as TSC
    from connections import get_tableau_token, load_config
    config = load_config(cp.get("_pulse_profile_key") or cp.get("_profile_key"), connection_type="tableau_cloud")
    server, _, _ = get_tableau_token(config)
    try:
        wb = server.workbooks.get_by_id(cp["pulse_wb_luid"])
        server.workbooks.populate_views(wb)
        # The dashboard: twb_builder adds it after the worksheets, named "{Company} — Overview" (sheet_type isn't populated)
        views = ([v for v in wb.views if (getattr(v, "sheet_type", "") or "").lower() == "dashboard"]
                 or [v for v in wb.views if v.name.endswith("Overview")] or wb.views[-1:])
        if not views:
            raise RuntimeError("the workbook has no views")
        server.views.populate_image(views[0], TSC.ImageRequestOptions(viz_width=1400, viz_height=1000, maxage=1))
        open(out, "wb").write(views[0].image)
    finally:
        server.auth.sign_out()


def capture(slug, log=print):
    """Take every picture this demo can have. Returns {key: path}; failures are logged, not raised."""
    cp = json.load(open(_cp_path(slug)))
    d = os.path.join(ROOT, "demos", slug, "shots")
    os.makedirs(d, exist_ok=True)
    sf = cp.get("_next_profile_key") or cp.get("_profile_key")
    jobs = []
    dash = cp.get("composed_dash_api") or cp.get("dash_api")
    if dash and cp.get("dash_done", True):
        jobs.append(("next_dashboard", "Tableau Next dashboard",
                     lambda out: _org_shot(sf, f"/tableau/dashboard/{dash}/view", out, log=log), "jpg"))
    if cp.get("crma_dashboard_id"):
        jobs.append(("crma_dashboard", "CRM Analytics dashboard",
                     lambda out: _org_shot(sf, f"/analytics/dashboard/{cp['crma_dashboard_id']}", out, wait=45, log=log), "jpg"))
    if cp.get("pulse_wb_luid"):
        jobs.append(("pulse_workbook", "Tableau workbook", lambda out: _pulse_workbook(cp, out), "png"))
    if not jobs:
        log("Nothing to picture: this demo has no dashboard or workbook.")
    if any(key != "pulse_workbook" for key, *_ in jobs):   # the org captures drive a browser; the workbook doesn't
        sys.path.insert(0, ROOT)
        import deps
        ready = deps.browser_ready(log=log)
        if not ready["ok"]:
            log(f"  {ready['output']}")
    shots = dict(cp.get("walkthrough_shots") or {})
    for key, label, run, ext in jobs:
        out = os.path.join(d, f"{key}.{ext}")
        log(f"Picturing the {label}…")
        try:
            run(out)
            shots[key] = out
        except ImportError:
            log("  skipped: Playwright isn't installed (python -m playwright install chromium)")
        except Exception as ex:
            log(f"  skipped: {str(ex)[:300]}")
    cp = json.load(open(_cp_path(slug)))   # re-read: a build may have saved meanwhile
    cp["walkthrough_shots"], cp["walkthrough_shots_at"] = shots, time.strftime("%Y-%m-%d %H:%M")
    json.dump(cp, open(_cp_path(slug), "w"), indent=2, default=str)
    return shots


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    got = capture(sys.argv[1])
    sys.path.insert(0, os.path.join(ROOT, "web-ui"))
    from builder import regenerate_walkthrough
    print(f"{len(got)} picture(s); walkthrough rewritten: {regenerate_walkthrough(sys.argv[1])}")
