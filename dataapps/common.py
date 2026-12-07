"""Shared pieces of the data app engines: checkpoints, AIO demo lookup, the story brief, Claude calls.

A data app lives in demos/{slug}/ with a checkpoint {slug}_data_app_{platform}.json. When the source is
an AIO demo, slug is that demo's folder, so the app sits next to the demo it was built from.
"""

import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

PLATFORMS = ("next", "cloud")


def step(name, detail=""):
    """Progress line the Web UI turns into step badges: `[step] detail`, then `[step] done`."""
    print(f"[{name}] {detail}".rstrip(), flush=True)


def slugify(text, max_len=48):
    s = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    return s[:max_len].strip("_") or "data_app"


def app_dir(slug):
    d = os.path.join(ROOT, "demos", slug)
    os.makedirs(d, exist_ok=True)
    return d


def cp_path(slug, platform):
    return os.path.join(ROOT, "demos", slug, f"{slug}_data_app_{platform}.json")


def load_cp(slug, platform):
    p = cp_path(slug, platform)
    return json.load(open(p)) if os.path.exists(p) else {}


def save_cp(slug, platform, cp):
    app_dir(slug)
    json.dump(cp, open(cp_path(slug, platform), "w"), indent=2)


def demo_checkpoints():
    """(slug, checkpoint) for every AIO demo build (not transfers or data apps)."""
    out = []
    for p in sorted(glob.glob(os.path.join(ROOT, "demos", "*", "*_checkpoint.json"))):
        slug = os.path.basename(os.path.dirname(p))
        if os.path.basename(p) != f"{slug}_checkpoint.json":
            continue
        try:
            out.append((slug, json.load(open(p))))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def aio_demos(platform, profile):
    """AIO demos built on this connection: Next ones carry an SDM, Cloud ones a Pulse datasource."""
    demos = []
    for slug, cp in demo_checkpoints():
        company = cp.get("company") or (cp.get("story_config") or {}).get("company") or slug
        if platform == "next":
            key = cp.get("_next_profile_key") or cp.get("_profile_key")
            if cp.get("sdm_api") and key == profile:
                demos.append({"slug": slug, "company": company, "source": cp["sdm_api"],
                              "workspace": cp.get("ws_api", ""), "built": cp.get("build_date", "")})
        else:
            key = cp.get("_pulse_profile_key") or cp.get("_profile_key")
            if cp.get("pulse_datasource_id") and key == profile:
                demos.append({"slug": slug, "company": company, "source": cp["pulse_datasource_id"],
                              "source_name": cp.get("pulse_datasource_name", ""),
                              "project": cp.get("pulse_project_id", ""), "built": cp.get("build_date", "")})
    return sorted(demos, key=lambda d: d["built"], reverse=True)


def existing_apps(platform, profile):
    """Data apps already built on this connection (from their checkpoints), newest first."""
    apps = []
    for p in glob.glob(os.path.join(ROOT, "demos", "*", f"*_data_app_{platform}.json")):
        slug = os.path.basename(os.path.dirname(p))
        if os.path.basename(p) != f"{slug}_data_app_{platform}.json":
            continue
        try:
            cp = json.load(open(p))
        except (OSError, json.JSONDecodeError):
            continue
        if cp.get("profile") != profile or not cp.get("url"):
            continue
        apps.append({"slug": slug, "title": cp.get("label") or cp.get("title") or slug,
                     "source": cp.get("sdm") if platform == "next" else cp.get("datasource_id"),
                     "source_name": cp.get("sdm") if platform == "next" else cp.get("datasource", ""),
                     "published": cp.get("published", "")})
    return sorted(apps, key=lambda a: a["published"], reverse=True)


def demo_for_source(platform, source):
    """The AIO demo whose SDM / Pulse datasource is this source, if any: (slug, checkpoint)."""
    field = "sdm_api" if platform == "next" else "pulse_datasource_id"
    for slug, cp in demo_checkpoints():
        if cp.get(field) == source:
            return slug, cp
    return None, None


LOGO_EXTS = ("svg", "png", "jpg", "webp")
LOGO_MIME = {"svg": "image/svg+xml", "png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}


def logo_file(slug):
    """The customer's logo in the demo folder (data_app_logo.<ext>), or None."""
    for ext in LOGO_EXTS:
        p = os.path.join(ROOT, "demos", slug, f"data_app_logo.{ext}")
        if os.path.exists(p):
            return p
    return None


def customer_brand(slug, company, url, fallback=None, log=print):
    """The customer's logo, colors and fonts for a branded app, read from their site (customer_qa.brand, which saves
    the logo as data_app_logo.<ext>). When the site can't be read, the story research's brand colors; else None."""
    if url:
        try:
            import customer_qa
            b = customer_qa.brand(slug, company, url if "://" in url else "https://" + url)
            for n in b.get("notes") or []:
                log(f"  branding: {n}")
            log(f"  branding: {b['primary']} from {b.get('site') or url}" + (", with the logo" if b.get("logo_file") else ""))
            return b
        except Exception as e:
            log(f"  branding: couldn't read {url} ({str(e)[:160]})")
    fb = fallback or {}
    if fb.get("primary"):
        log(f"  branding: using the story research's brand colors ({fb['primary']})")
        return {"company": company, "primary": fb["primary"], "palette": [c for c in (fb.get("secondary"),) if c],
                "fonts": [], "font_stack": "", "logo_file": "", "notes": ["colors only, from the story research"]}
    log("  branding: no brand found, building without it")
    return None


def brand_brief(brand, platform, slug):
    """The branding as instructions for Claude. The logo itself never goes to Claude: Cloud packages the file,
    Next gets it from src/brand.ts (written by AIO, see brand_module)."""
    if not brand:
        return ""
    lines = [f"Customer branding (the SE asked for the app in {brand.get('company') or 'the customer'}'s brand; follow it):",
             f"- Primary brand color {brand['primary']}: the accent (header, the primary KPI, selected states, the "
             "main series). Keep the theme's danger/success colors for bad and good, and keep text readable on it"]
    if brand.get("palette"):
        lines.append(f"- Other brand colors: {', '.join(brand['palette'][:4])} (secondary series, never for bad/good)")
    has_logo = bool(logo_file(slug)) and bool(brand.get("logo_file"))
    if platform == "cloud":
        if brand.get("font_stack"):
            lines.append(f"- Font: pass font: {json.dumps(brand['font_stack'])} to AIO.start")
        lines.append(f"- Pass brand: '{brand['primary']}' to AIO.start" +
                     (f", and logo: 'src/logo.{os.path.splitext(logo_file(slug))[1][1:]}' (the logo is supplied)" if has_logo else ""))
    else:
        lines.append(f"- Set accent: '{brand['primary']}' in the PageShell theme")
        lines.append("- `import { LOGO, BRAND_FONT } from '../brand';` (AIO supplies this file): " +
                     ("show the logo in the header with room around it (it sat tight against the top-left corner), e.g. "
                      "<div style={{ display: 'flex', alignItems: 'center', gap: 16, padding: '12px 8px 6px' }}>"
                      "<img src={LOGO} alt=\"\" style={{ height: 32, display: 'block' }} /><AppHeader … /></div>; "
                      if has_logo else "LOGO is an empty string (no logo was found), so don't show it; ") +
                     "put fontFamily: BRAND_FONT on the page's outer wrapper")
    return "\n".join(lines)


def brand_module(brand, slug):
    """src/brand.ts for a branded Next app: the logo as a data URI and the font stack."""
    import base64
    logo, p = "", logo_file(slug) if brand and brand.get("logo_file") else None
    if p:
        ext = os.path.splitext(p)[1][1:]
        with open(p, "rb") as f:
            logo = f"data:{LOGO_MIME[ext]};base64," + base64.b64encode(f.read()).decode()
    font = (brand or {}).get("font_stack") or "inherit"
    return (f"// Written by AIO: the customer's logo and font (the page imports them)\n"
            f"export const LOGO = {json.dumps(logo)};\nexport const BRAND_FONT = {json.dumps(font)};\n")


def story_brief(cp):
    """The demo's story as plain text for Claude: what's wrong, where, why, the counter-trend, the metrics."""
    if not cp:
        return ""
    story = cp.get("story") or {}
    sc = cp.get("story_config") or {}
    lines = [f"Company: {cp.get('company') or sc.get('company', '')}"]
    for key, label in (("headline", "Story"), ("signal_description", "Signal")):
        if story.get(key):
            lines.append(f"{label}: {story[key]}")
    if sc.get("root_cause"):
        lines.append(f"Root cause: {sc['root_cause']}")
    plan = sc.get("signal_plan") or {}
    if plan.get("culprit"):
        lines.append(f"Culprit segment: {plan['culprit'].get('dimension')} = {plan['culprit'].get('value')}")
    if plan.get("culprit_detail"):
        d = plan["culprit_detail"]
        lines.append(f"Drill-down within the culprit: {d.get('dimension')} = {d.get('value')}")
    if plan.get("counter_trend_metric"):
        lines.append(f"Counter-trend metric (improves while the rest decline): {plan['counter_trend_metric']}")
    if plan.get("onset_months_ago"):
        lines.append(f"Signal started about {plan['onset_months_ago']} months ago")
    for m in sc.get("metric_config") or story.get("metric_config") or []:
        better = "lower is better" if m.get("sentiment") == "up_is_bad" else "higher is better"
        unit = m.get("unit") or ("percent" if m.get("number_format") == "Percentage" else "")
        lines.append(f"Metric: {m.get('label')} ({m.get('agg', '')}, {better}{', ' + unit if unit else ''})"
                     f"{': ' + m['description'] if m.get('description') else ''}")
    return "\n".join(lines)


def metric_hints(cp):
    """label -> {agg, unit, sentiment} from the demo's METRIC_CONFIG (used to pick aggregations)."""
    sc = (cp or {}).get("story_config") or {}
    out = {}
    for m in sc.get("metric_config") or (cp or {}).get("story", {}).get("metric_config") or []:
        out[m.get("label", "")] = {"agg": (m.get("agg") or "").lower(), "unit": m.get("unit", ""),
                                   "sentiment": m.get("sentiment", "")}
    return out


CONTEXT_MAX_FILES = 10
CONTEXT_MAX_CHARS = 60000        # per text file (already trimmed by the upload)
CONTEXT_MAX_IMAGE = 5_000_000    # bytes of data URL per image


def context_path(slug):
    return os.path.join(ROOT, "demos", slug, "data_app_context.json")


def load_context(slug):
    """Files the SE attached for this app: [{name, type: "text", text} | {name, type: "image", data_url}]."""
    p = context_path(slug)
    try:
        return json.load(open(p)) if os.path.exists(p) else []
    except (OSError, json.JSONDecodeError):
        return []


def clean_context(files):
    """The attachments a page sent, checked and trimmed (bad entries dropped)."""
    out = []
    for f in (files or [])[:CONTEXT_MAX_FILES]:
        if not isinstance(f, dict) or not str(f.get("name") or "").strip():
            continue
        name = str(f["name"])[:200]
        if f.get("type") == "image" and str(f.get("data_url", "")).startswith("data:image/") \
                and len(f["data_url"]) <= CONTEXT_MAX_IMAGE:
            out.append({"name": name, "type": "image", "data_url": f["data_url"]})
        elif isinstance(f.get("text"), str) and f["text"].strip():
            out.append({"name": name, "type": "text", "text": f["text"][:CONTEXT_MAX_CHARS]})
    return out


def save_context(slug, files):
    app_dir(slug)
    json.dump(clean_context(files), open(context_path(slug), "w"), indent=1)


def with_context(slug, prompt):
    """The prompt plus the SE's attached files: text inline, images as image blocks. A plain string when
    there are none (the prompt stays exactly as before)."""
    files = load_context(slug) if slug else []
    if not files:
        return prompt
    texts = [f for f in files if f["type"] == "text"]
    images = [f for f in files if f["type"] == "image"]
    note = ("\n\nFiles the SE provided (requirements, notes, examples). Follow them where they apply to this data; "
            "where they ask for something the data doesn't have, say so in the summary instead of inventing it.")
    for f in texts:
        note += f"\n\n### {f['name']}\n{f['text']}"
    if images:
        note += "\n\nImages attached: " + ", ".join(f["name"] for f in images) + " (shown below; e.g. mockups or a layout to follow)."
    blocks = [{"type": "text", "text": prompt + note}]
    for f in images:
        head, data = f["data_url"].split(",", 1)
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": head[5:].split(";")[0], "data": data}})
    return blocks if images else prompt + note


CUTOFF_RETRY_TOKENS = 128000   # the most the models write in one reply
CUTOFF_RETRY_EFFORT = "medium"   # thinking shares the budget; on a big rewrite, high effort left no room for the page


def ask_claude(system, user, raw_path):
    """Claude writes the app as JSON. Same credentials and model as Rev Intel drafting (the strongest
    model: the page has to build and run on the first publish)."""
    from revintel import llm
    try:
        return llm.ask_json(system, user, raw_path=raw_path, effort="high", max_tokens=48000)
    except llm.CutOff:   # a whole-page redesign plus the thinking for it can outgrow 48K
        print(f"  Claude's reply was cut off at 48,000 tokens — asking again with room for {CUTOFF_RETRY_TOKENS:,} "
              f"and less thinking…", flush=True)
        return llm.ask_json(system, user, raw_path=raw_path, effort=CUTOFF_RETRY_EFFORT, max_tokens=CUTOFF_RETRY_TOKENS)


QUESTIONS_SYSTEM = """You help a Salesforce solution engineer design a data app before it is built. Every app is
designed from scratch for its customer: there is no template. Read the brief and the files, then ask the 3-4
questions about how the app should LOOK and FEEL that the brief leaves open and that change the design the most:
brand colors, light or dark, imagery and visual style (e.g. photos, icons, illustration, a map or diagram of the
place, plain and data-dense), and what the first screen leads with. Skip anything the brief or files already
answer. Give each question 2-4 short, concrete options tailored to this customer (their real brand colors with hex
codes when you know them, the real places or things in their story), the most likely first. The SE can also type
their own answer, so don't add an "Other" option.
Return ONE JSON object in a ```json fence:
{"questions": [{"id": "colors", "question": "Which colors?", "options": ["Mizzou gold #F1B82D and black", "Neutral light gray"]}]}"""


def design_questions(company, brief, files=None, source_name=""):
    """3-4 questions about the app's look, tailored to the brief and the SE's files (the page asks them before a build)."""
    from revintel import llm
    from claude_model import pick
    user = f"Customer: {company or 'not given'}\n"
    if source_name:
        user += f"Data: {source_name}\n"
    user += f"\nThe SE's brief:\n{brief or '(none: build around what the data shows)'}"
    for f in clean_context(files):
        user += (f"\n\n### {f['name']}\n{f['text'][:6000]}" if f["type"] == "text"
                 else f"\n\n(Image attached: {f['name']})")
    text = llm.call(QUESTIONS_SYSTEM, user, effort="low", max_tokens=2000, model=pick("chat"))
    out = json.loads(llm.extract(text))
    qs = []
    for q in (out.get("questions") or [])[:4]:
        opts = [str(o)[:160] for o in (q.get("options") or []) if str(o).strip()][:4]
        if q.get("question") and opts:
            qs.append({"id": str(q.get("id") or len(qs))[:40], "question": str(q["question"])[:200], "options": opts})
    return qs


def design_brief(answers):
    """The SE's answers to the design questions, as text for the data and app prompts."""
    lines = [f"- {a['question'].rstrip('?')}: {a['answer']}" for a in (answers or [])
             if isinstance(a, dict) and str(a.get("question", "")).strip() and str(a.get("answer", "")).strip()]
    return ("Design choices the SE made (follow them):\n" + "\n".join(lines)) if lines else ""


def quick_claude(system, user, max_tokens=2000):
    """A short, fast Claude reply (the Web UI chat's model): classifying and answering chat messages."""
    from revintel import llm
    from claude_model import pick
    return llm.call(system, user, effort="low", max_tokens=max_tokens, model=pick("chat")).strip()


def app_fingerprint(app):
    """A short hash of an app's content, to tell whether a saved change was written against it."""
    import hashlib
    return hashlib.sha1(json.dumps(app or {}, sort_keys=True).encode()).hexdigest()[:16]


def keep_pending(cp, feedback, app):
    """Save a change Claude has written before it's published. A long revise that failed after Claude
    finished (Brad 2026-12-07: MCP concurrent_request at publish, 26 minutes in) can then be
    published again without another Claude call."""
    cp["pending"] = {"feedback": feedback, "base": app_fingerprint(cp.get("app")),
                     "result": app_fingerprint(_recorded(app)), "app": app}


def _recorded(app):
    return {k: app[k] for k in ("spec", "page", "summary", "findings", "changes") if k in app}


def pending_change(cp, feedback):
    """The saved change for this same request, or None. It counts while the app is still the one it was
    written against, or is already this change (the draft was written, the publish failed); otherwise
    the app has moved on and the saved change is dropped."""
    pend = cp.get("pending")
    if not pend:
        return None
    now = app_fingerprint(cp.get("app"))
    if now not in (pend.get("base"), pend.get("result")):
        cp.pop("pending", None)
        return None
    return pend["app"] if feedback and pend.get("feedback") == feedback else None


def pending_drafted(cp):
    """True when the recorded app already is the saved change (so it isn't pushed to history twice)."""
    pend = cp.get("pending") or {}
    return bool(pend) and app_fingerprint(cp.get("app")) == pend.get("result")


def push_history(cp, keep=10):
    """Keep the app being replaced, so a revise can be undone."""
    if cp.get("app"):
        cp.setdefault("history", []).append({"app": cp["app"], "at": cp.get("published", ""),
                                             "revision": cp.get("revision"), "title": cp.get("title") or cp.get("label")})
        cp["history"] = cp["history"][-keep:]


def read_asset(name):
    return open(os.path.join(ASSETS, name), encoding="utf-8").read()


def rows_preview(rows, limit=24):
    """A probe result as compact text for the prompt."""
    if not rows:
        return "(no rows)"
    shown = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()} for r in rows[:limit]]
    out = json.dumps(shown, default=str)
    if len(rows) > limit:
        out += f" … ({len(rows)} rows)"
    return out
