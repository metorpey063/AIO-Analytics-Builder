"""Customer Q&A: answer a customer's questions on one branded, clickable page (/customer-qa).

Claude does the creative part (reads the questions, researches the answers, writes the spec); this module
does the rest the same way every time:

    brand    the company's logo, colors and fonts from its website -> demos/{slug}/{slug}_qa_brand.json
    draft    (the Web UI's path) Claude pulls out the questions, AIO searches help.tableau.com / help.salesforce.com
             and reads the top pages, Claude writes the spec, check runs with one fix round; --feedback revises
    check    the spec's structure and its tone rules (names, grading words, offers) -> errors / warnings
    build    the dataset, a standalone HTML file anyone can open, a picture of it, and (with --profile and
             --project) the same page as a Tableau Cloud data app on a published datasource
    remove   the workbook and datasource a build published (nothing else)

    python3 customer_qa.py brand  --slug S --company "Roadsafe" --url https://www.roadsafetraffic.com
    python3 customer_qa.py draft  --slug S --company "Roadsafe" --questions-file notes.txt \
                                  [--compare "Tableau Server|Tableau Cloud"] [--exclude "Name,Name"] [--feedback "..."]
    python3 customer_qa.py check  --slug S
    python3 customer_qa.py build  --slug S [--profile <tableau connection> --project <project LUID>]
    python3 customer_qa.py remove --slug S

The spec is demos/{slug}/{slug}_qa.json (format in .claude/commands/customer-qa.md). The page is the Cloud
data app runtime's expandable cards (dataapps/assets/cloud/aio.js, app.cards).
"""
import argparse
import base64
import colorsys
import html as htmlmod
import io
import json
import os
import re
import sys
from collections import Counter
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import aio_http as requests

ROOT = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(ROOT, "dataapps", "assets", "cloud")
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0 Safari/537.36"}
SYSTEM_FONTS = "-apple-system, 'Segoe UI', Roboto, sans-serif"
ICON_FONTS = re.compile(r"awesome|icomoon|dashicons|glyph|icon|material symbols|eicons|slick|swiper|revicons", re.I)
GENERIC_FONTS = {"inherit", "initial", "unset", "sans-serif", "serif", "monospace", "system-ui", "-apple-system",
                 "blinkmacsystemfont", "cursive", "fantasy", "arial", "helvetica", "helvetica neue", "segoe ui",
                 "menlo", "consolas", "monaco", "courier", "courier new", "times", "times new roman"}
TONES = {"good", "warn", "bad", "flat"}
GRADING = re.compile(r"\b(partly true|partially true|true|false|valid|invalid|wrong|myth|incorrect|misconception)\b", re.I)
OFFERS = re.compile(r"\b(we'll|we will|we can|we'd|we would|let us|our team will|happy to|schedule a|book a|"
                    r"set up a call|workshop|we propose|we recommend)\b", re.I)
MAX_BLOCKS = 3


def demo_dir(slug):
    d = os.path.join(ROOT, "demos", slug)
    os.makedirs(d, exist_ok=True)
    return d


def path(slug, suffix):
    return os.path.join(demo_dir(slug), f"{slug}_{suffix}")


def load_json(p, default=None):
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else default


def save_json(p, obj):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)


# ── Brand ────────────────────────────────────────────────────────────────────

class _Page(HTMLParser):
    """The bits of a home page brand extraction needs: images, links, metas and inline CSS."""

    def __init__(self):
        super().__init__()
        self.imgs, self.links, self.metas, self.css = [], [], [], []
        self._in_style = False
        self._depth_header = 0

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "header":
            self._depth_header += 1
        if tag == "img":
            a["_in_header"] = self._depth_header > 0
            self.imgs.append(a)
        elif tag == "link":
            self.links.append(a)
        elif tag == "meta":
            self.metas.append(a)
        elif tag == "style":
            self._in_style = True
        if a.get("style"):
            self.css.append(a["style"])

    def handle_endtag(self, tag):
        if tag == "style":
            self._in_style = False
        if tag == "header" and self._depth_header:
            self._depth_header -= 1

    def handle_data(self, data):
        if self._in_style:
            self.css.append(data)


def _get(url, timeout=30):
    r = requests.get(url, headers=UA, timeout=timeout, allow_redirects=True)
    r.raise_for_status()
    return r


def _logo_candidates(page, base, company):
    word = (company.split()[0] if company else "").lower()
    out = []
    for a in page.imgs:
        src = a.get("src") or a.get("data-src") or ""
        if not src or src.startswith("data:"):
            continue
        hay = " ".join([src, a.get("alt", ""), a.get("class", ""), a.get("id", "")]).lower()
        score = (10 if "logo" in hay else 0) + (3 if word and word in hay else 0) + (2 if a.get("_in_header") else 0)
        if score:
            out.append((score, urljoin(base, src)))
    for a in page.links:
        rel = a.get("rel", "").lower()
        if "apple-touch-icon" in rel and a.get("href"):
            out.append((2, urljoin(base, a["href"])))
    for a in page.metas:
        if a.get("property", "").lower() == "og:image" and a.get("content"):
            out.append((1, urljoin(base, a["content"])))
    seen, ranked = set(), []
    for s, u in sorted(out, key=lambda t: -t[0]):
        if u not in seen:
            seen.add(u)
            ranked.append(u)
    return ranked


def _saturated(rgb):
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    return s >= 0.35 and 0.2 <= v <= 0.97


def _hex(rgb):
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def _rgb(hx):
    hx = hx.lstrip("#")
    if len(hx) == 3:
        hx = "".join(c * 2 for c in hx)
    return tuple(int(hx[i:i + 2], 16) for i in (0, 2, 4))


def _logo_color(data, ext):
    """The logo's main saturated color (raster: pixel count; SVG: its fills)."""
    if ext == "svg":
        hexes = [h for h in re.findall(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", data.decode("utf-8", "ignore"))
                 if _saturated(_rgb(h))]
        return _hex(_rgb(Counter(h.upper() for h in hexes).most_common(1)[0][0])) if hexes else None
    from PIL import Image
    img = Image.open(io.BytesIO(data)).convert("RGBA")
    img.thumbnail((160, 160))
    bins = Counter()
    sums = {}
    for r, g, b, a in img.getdata():
        if a < 200 or not _saturated((r, g, b)):
            continue
        k = (r // 24, g // 24, b // 24)
        bins[k] += 1
        s = sums.setdefault(k, [0, 0, 0])
        s[0] += r; s[1] += g; s[2] += b
    if not bins:
        return None
    k, n = bins.most_common(1)[0]
    return _hex(tuple(round(c / n) for c in sums[k]))


def _css_text(page, base, html_text):
    """Inline CSS plus up to 4 same-site stylesheets."""
    texts = list(page.css)
    host = urlparse(base).netloc
    sheets = [urljoin(base, a["href"]) for a in page.links
              if "stylesheet" in a.get("rel", "").lower() and a.get("href")]
    for u in [u for u in sheets if urlparse(u).netloc in ("", host)][:4]:
        try:
            r = _get(u, timeout=20)
            if len(r.content) < 3_000_000:
                texts.append(r.text)
        except Exception:
            pass
    return "\n".join(texts), sheets + re.findall(r"https://fonts\.googleapis\.com/css2?\?[^\"'\s>]+", html_text)


def _fonts(css, font_urls):
    fams = []
    for u in font_urls:
        for fam in re.findall(r"family=([^&]+)", htmlmod.unescape(u)):   # css: A:400|B ; css2: one family= each
            for part in fam.split("|"):
                fams.append(part.split(":")[0].replace("+", " ").strip())
    fams += [f.strip(" '\"") for f in re.findall(r"@font-face\s*{[^}]*?font-family\s*:\s*([^;}]+)", css, re.I)]
    decl = Counter()
    for stack in re.findall(r"font-family\s*:\s*([^;}{]+)", css, re.I):
        first = stack.split(",")[0].strip(" '\"!").replace("!important", "").strip()
        decl[first] += 1
    fams += [f for f, _ in decl.most_common(12)]
    out = []
    for f in fams:
        if f and f.lower() not in GENERIC_FONTS and not ICON_FONTS.search(f) and not f.startswith("var(") \
                and f not in out:
            out.append(f)
    return out[:4]


def brand(slug, company, url):
    """Find the logo, brand colors and fonts on the company's site. Saves {slug}_qa_brand.json and the logo
    as data_app_logo.<ext> (the Cloud data app packages it from there). Review it: it's a best guess."""
    r = _get(url)
    base, text = r.url, r.text
    page = _Page()
    page.feed(text)
    notes = []
    logo_file, logo_url, logo_color = "", "", None
    for cand in _logo_candidates(page, base, company)[:6]:
        try:
            lr = _get(cand, timeout=20)
        except Exception:
            continue
        ctype = lr.headers.get("content-type", "").lower()
        ext = ("svg" if "svg" in ctype or cand.lower().split("?")[0].endswith(".svg") else
               "png" if "png" in ctype else "jpg" if "jpeg" in ctype or "jpg" in ctype else
               "webp" if "webp" in ctype else "")
        if not ext:
            continue
        for old in ("png", "svg", "jpg", "webp"):
            p = os.path.join(demo_dir(slug), f"data_app_logo.{old}")
            if os.path.exists(p):
                os.remove(p)
        logo_file = os.path.join(demo_dir(slug), f"data_app_logo.{ext}")
        with open(logo_file, "wb") as f:
            f.write(lr.content)
        logo_url = cand
        try:
            logo_color = _logo_color(lr.content, ext)
        except Exception as e:
            notes.append(f"couldn't read the logo's colors: {e}")
        break
    if not logo_file:
        notes.append("no logo found on the page: add one as data_app_logo.png in the demo folder, or leave it out")
    css, font_urls = _css_text(page, base, text)
    hexes = Counter(_hex(_rgb(h)) for h in re.findall(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b(?![0-9a-fA-F])", css + text)
                    if _saturated(_rgb(h)))
    palette = [h for h, _ in hexes.most_common(8)]
    primary = logo_color or (palette[0] if palette else "#1F6FEB")
    if not logo_color:
        notes.append("primary color is the site's most used CSS color, not the logo's: check it")
    fonts = _fonts(css, font_urls)
    stack = (", ".join(f"'{f}'" for f in fonts[:2]) + ", " if fonts else "") + SYSTEM_FONTS
    out = {"company": company, "site": base, "primary": primary, "palette": palette, "fonts": fonts,
           "font_stack": stack, "logo_file": os.path.basename(logo_file) if logo_file else "", "logo_url": logo_url,
           "notes": notes}
    save_json(path(slug, "qa_brand.json"), out)
    return out


# ── Spec check ───────────────────────────────────────────────────────────────

def _texts(spec):
    """Every customer-facing string in the spec, with where it came from."""
    for k in ("title", "subtitle", "headline", "intro"):
        if spec.get(k):
            yield k, spec[k]
    for q in spec.get("questions", []):
        qid = q.get("id", "?")
        for k in ("question", "context", "badge", "note"):
            if q.get(k):
                yield f"{qid}.{k}", q[k]
        for i, b in enumerate(q.get("blocks", []), 1):
            yield f"{qid}.block{i}", b
        for row in q.get("checklist", []):
            for k in ("item", "left", "right"):
                if row.get(k):
                    yield f"{qid}.checklist", row[k]
        for c in q.get("charts", []):
            for k in ("title", "label", "display"):
                if c.get(k):
                    yield f"{qid}.chart", c[k]


def check(spec):
    """(errors, warnings). Errors stop a build; warnings are the tone rules Claude should fix or justify."""
    errors, warnings = [], []
    for k in ("company", "title", "headline", "questions"):
        if not spec.get(k):
            errors.append(f"missing `{k}`")
    blocks = spec.get("block_labels") or []
    if not 1 <= len(blocks) <= MAX_BLOCKS:
        errors.append(f"`block_labels` needs 1-{MAX_BLOCKS} labels (the panels each card opens to)")
    qs = spec.get("questions") or []
    if len(qs) > 12:
        warnings.append(f"{len(qs)} questions: more than 12 gets long to present; group or trim them")
    ids = [q.get("id") for q in qs]
    if len(set(ids)) != len(ids) or any(not i for i in ids):
        errors.append("every question needs a unique `id` (Q1, Q2, ...)")
    has_compare = any(q.get("checklist") for q in qs)
    if has_compare and not (spec.get("compare") or {}).get("left") and not (spec.get("compare") or {}).get("right"):
        errors.append("checklists need `compare: {left, right}` (the two column headings, e.g. Tableau Server / Tableau Cloud)")
    for q in qs:
        qid = q.get("id", "?")
        if not q.get("question"):
            errors.append(f"{qid}: missing `question`")
        elif len(q["question"]) > 120:
            warnings.append(f"{qid}: question is {len(q['question'])} characters; keep it under 120")
        if not q.get("badge"):
            errors.append(f"{qid}: missing `badge` (a short outcome, e.g. Built in, Covered, Yours to keep)")
        if q.get("tone", "good") not in TONES:
            errors.append(f"{qid}: tone must be one of {sorted(TONES)}")
        bl = q.get("blocks") or []
        if len(bl) != len(blocks):
            errors.append(f"{qid}: {len(bl)} blocks, but block_labels has {len(blocks)}")
        for i, b in enumerate(bl, 1):
            if len(b) > 700:
                warnings.append(f"{qid}: block {i} is {len(b)} characters; keep it under 700")
        for row in q.get("checklist", []):
            for side in ("left", "right"):
                if row.get(side) and not re.match(r"\s*(yes|no|partly)\b", row[side], re.I):
                    warnings.append(f"{qid}: checklist cell \"{row[side][:40]}\" doesn't start Yes / No / Partly "
                                    "(it shows a plain bullet)")
        for c in q.get("charts", []):
            if not isinstance(c.get("value"), (int, float)):
                errors.append(f"{qid}: chart \"{c.get('label')}\" needs a numeric `value`")
        if not q.get("sources") and not q.get("no_sources"):
            warnings.append(f"{qid}: no `sources`; cite where each fact came from (or set no_sources: true)")
    names = [n for n in spec.get("exclude_names", []) if n.strip()]
    allow_offers = spec.get("allow_offers", False)
    for where, text in _texts(spec):
        for n in names:
            if re.search(r"\b" + re.escape(n) + r"\b", text, re.I):
                errors.append(f"{where}: mentions \"{n}\" (listed in exclude_names)")
        if where.endswith(".badge") and GRADING.search(text):
            warnings.append(f"{where}: \"{text}\" grades the question; use an outcome (Covered, Built in, Handled for you)")
        m = OFFERS.search(text)
        if m and not allow_offers:
            warnings.append(f"{where}: \"{m.group(0)}\" offers work or a next step; state the outcome instead "
                            "(set allow_offers: true if the SE wants offers)")
    return errors, warnings


# ── Draft (AIO's own Claude call: what the skill's Steps 3-4 do in Claude Code) ─

ALLOWED_DOCS = ("help.tableau.com", "help.salesforce.com", "docs.salesforce.com")
PAGE_CHARS = 7000        # text kept per fetched page
PAGES_PER_QUESTION = 2
MAX_QUESTIONS = 10

WRITING_RULES = """Writing rules (SEs asked for every one of these):
1. No people's names anywhere on the page (the page usually goes back to the people who asked). Write each
   question as a "we" question from the customer's team, and `context` as why it matters to the business,
   never a quote from someone.
2. Badges are outcomes, never grades: "Built in", "Covered", "Handled for you", "Managed for you",
   "Yours to keep". Never "Partly true", "True", "Valid", "Myth".
3. No offers of work (no "we'll build", workshops, calls, side-by-side rebuilds, "we recommend"). The page
   answers the question and moves on: it should speed a decision up, not add a step.
4. Show why the worry goes away: name what the control or habit protected ("rollbacks fixed version
   mismatches"), then what changes so it's no longer needed. Lead with what the customer gains.
5. Stay honest where it matters: keep real limits in the checklist or the `note` (e.g. "Raw SQL on the
   backend tables: No"). The customer will check, and a page that admits the trade-off is believed.
6. Short: a question under 120 characters, a block under ~90 words. Plain words. Every number and claim
   must come from the research excerpts given; leave out what they don't support (say so in `note` if it
   matters). Never repeat a claim from the questions text without a source."""

SPEC_FORMAT = """Return one JSON object in a ```json fence:
{"title": "<Company>: <topic>", "subtitle": "<who asked, what was checked, the date>. Click a question to open it.",
 "headline": "<N> questions, and <what the reader gets>", "intro": "Each card shows <what the blocks are>.",
 "block_labels": ["<panel 1>", "<panel 2>", "<panel 3, the takeaway>"],
 "questions": [{"id": "Q1", "question": "...", "context": "why it matters to <Company>", "badge": "<outcome>",
   "tone": "good|warn|flat", "blocks": ["...", "...", "..."],
   "checklist": [{"item": "...", "left": "Yes: ...|No: ...|Partly: ...", "right": "Yes: ...", "source": "<url>"}],
   "charts": [{"title": "<chart, with unit>", "label": "...", "value": 5, "display": "5 TB", "source": "<url>"}],
   "note": "<edition / licensing caveat, or what couldn't be confirmed>", "sources": ["<url>", "..."]}]}
- block_labels: 2-3 panels, the same for every question. With a comparison, e.g. "On <left> today",
  "What changes on <right>", "What it means for <Company>"; without, e.g. "The short answer", "How it works",
  "What it means for <Company>". Every question has exactly that many blocks.
- checklist (3-6 rows) only when there's a comparison: left is the first side, right the second; every cell
  starts Yes: / No: / Partly:. charts are optional: only for numbers in the excerpts, 2-4 bars per title.
- sources: the excerpt URLs the question's facts came from."""


def _allowed(url):
    host = urlparse(url).netloc.lower()
    return any(host == d or host.endswith("." + d) for d in ALLOWED_DOCS)


def _page_text(url):
    """Readable text of a docs page ('' when it can't be read, e.g. Salesforce Help's script-only pages)."""
    try:
        r = _get(url, timeout=30)
    except Exception:
        return ""
    t = r.text
    if "<html" in t[:2000].lower():
        t = re.sub(r"(?is)<(script|style|nav|header|footer)[^>]*>.*?</\1>", " ", t)
        t = htmlmod.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()
    return "" if len(t) < 400 or "Sorry to interrupt" in t[:600] else t[:PAGE_CHARS]


def _rendered(urls):
    """{url: text} for script-only pages (Salesforce Help articles), read in Playwright's Chromium."""
    out = {}
    try:
        import deps
        if not urls or not deps.browser_ready(log=lambda m: None).get("ok"):
            return out
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page()
            for u in urls:
                try:
                    pg.goto(u, wait_until="domcontentloaded", timeout=45000)
                    pg.wait_for_function("document.body && document.body.innerText.length > 1500", timeout=25000)
                    pg.wait_for_timeout(1200)
                    t = pg.evaluate("(document.querySelector('article, main, [role=main]') || document.body).innerText")
                    i = t.find("Publish Date")          # Help articles: skip the site banners above the title
                    t = t[max(0, t.rfind("\n", 0, max(0, i - 2))):] if i > 0 else t
                    out[u] = re.sub(r"\n\s*\n+", "\n", t).strip()[:PAGE_CHARS]
                except Exception:
                    out[u] = ""
            b.close()
    except Exception:
        pass
    return out


def _search(query):
    """Web results on the allowed docs sites only (web-ui/researcher's DuckDuckGo search)."""
    sys.path.insert(0, os.path.join(ROOT, "web-ui"))
    try:
        from researcher import _ddg_search
    except Exception:
        return []
    # DuckDuckGo here returns nothing for `site:` queries, so search plainly and keep the docs results.
    # Salesforce Help lists one article per language: keep the English one.
    hits, seen = [], set()
    for q in (query, f"{query} Tableau help"):
        for h in _ddg_search(q, max_results=10):
            url = h.get("url", "")
            if not _allowed(url):
                continue
            if "help.salesforce.com" in url:
                m = re.search(r"id=([\w.]+)", url)
                if m and "language=en" not in url and "language=" in url:
                    continue
                key = m.group(1) if m else url
            else:
                key = url.split("#")[0]
            if key not in seen:
                seen.add(key)
                hits.append(h)
    return hits


def research(questions, progress=print):
    """{qid: [{url, title, snippet, text}]}: the top docs pages for each question's searches."""
    out, cache = {}, {}
    for q in questions:
        hits, seen = [], set()
        for s in (q.get("searches") or [q["question"]])[:3]:
            progress(f"[research] {q['id']}: {s}")
            for h in _search(s):
                if h["url"] not in seen:
                    seen.add(h["url"])
                    hits.append(h)
        pages, read = [], 0
        for h in hits[:8]:
            text = ""
            if read < PAGES_PER_QUESTION:      # read the top pages that can be read; the rest stay snippets
                if h["url"] not in cache:
                    cache[h["url"]] = _page_text(h["url"])
                text = cache[h["url"]]
                read += bool(text)
            pages.append({"url": h["url"], "title": h.get("title", ""), "snippet": h.get("snippet", ""), "text": text})
        out[q["id"]] = pages
    # Script-only pages (Salesforce Help) come back empty from a plain fetch: read the top ones in Chromium
    need = []
    for pages in out.values():
        for pg in pages[:4]:
            if not pg["text"] and "help.salesforce.com" in pg["url"] and pg["url"] not in need:
                need.append(pg["url"])
    if need:
        progress(f"[research] reading {len(need)} Salesforce Help page(s) in the browser")
        got = _rendered(need[:8])
        for pages in out.values():
            for pg in pages:
                if not pg["text"] and got.get(pg["url"]):
                    pg["text"] = got[pg["url"]]
    return out


def _excerpts(found):
    parts = []
    for qid, pages in found.items():
        parts.append(f"### {qid}")
        if not pages:
            parts.append("(nothing found on the docs sites)")
        for p in pages:
            parts.append(f"- {p['title']} <{p['url']}>\n  {p['snippet']}" + (f"\n  ---\n{p['text']}\n  ---" if p["text"] else ""))
    return "\n".join(parts)


def _fixed(spec, inputs):
    """The fields the SE chose (never Claude's to change)."""
    spec["company"] = inputs["company"]
    spec["theme"] = inputs.get("theme") or "dark"
    spec["exclude_names"] = inputs.get("exclude_names") or []
    spec["checked"] = date.today().isoformat()
    left, right = ((inputs.get("compare") or []) + ["", ""])[:2]
    if left and right:
        spec["compare"] = {"left": left, "right": right}
    else:
        spec.pop("compare", None)
        for q in spec.get("questions", []):
            q.pop("checklist", None)
    return spec


def draft(slug, company, questions_text, compare=None, exclude_names=None, theme="dark", feedback="",
          progress=print):
    """Write demos/{slug}/{slug}_qa.json from the SE's questions: Claude pulls the questions out, AIO searches
    help.tableau.com / help.salesforce.com and reads the top pages, Claude writes the spec, then `check` runs
    with one fix round on errors. With `feedback`, revises the current spec against the saved research.
    Returns {spec, errors, warnings}."""
    sys.path.insert(0, ROOT)
    from revintel import llm
    compare = [c.strip() for c in (compare or []) if c and c.strip()][:2]
    inputs = {"company": company, "questions_text": questions_text, "compare": compare,
              "exclude_names": [n.strip() for n in (exclude_names or []) if n.strip()], "theme": theme}
    raw = path(slug, "qa_claude.txt")
    cmp_line = (f"Comparison shown in each card: {compare[0]} (left) vs {compare[1]} (right)." if len(compare) == 2
                else "No comparison: leave out checklists.")
    names = ", ".join(inputs["exclude_names"]) or "(none given; still name no one)"
    system = ("You write customer Q&A pages for a Salesforce / Tableau solution engineer. " + WRITING_RULES
              + "\n\n" + SPEC_FORMAT)
    current = load_json(path(slug, "qa.json"))
    if feedback and current:
        found = load_json(path(slug, "qa_research.json"), {}) or {}
        progress("[draft] revising the page with your feedback")
        user = (f"Company: {company}\n{cmp_line}\nNames to keep off the page: {names}\n\n"
                f"## The current page spec\n```json\n{json.dumps(current, indent=1)}\n```\n\n"
                f"## Change requested by the SE\n{feedback}\n\n## Research excerpts (the only allowed facts)\n"
                + _excerpts(found) + "\n\nReturn the whole revised spec (same format), changing only what the "
                "feedback asks for.")
        spec = llm.ask_json(system, user, raw_path=raw, effort="medium", max_tokens=32000)
    else:
        if not questions_text.strip():
            raise SystemExit("Paste the questions, or upload the transcript or document they're in.")
        progress("[questions] finding the questions in what you gave")
        qs = llm.ask_json(
            "You pull a customer's questions out of notes, emails or call transcripts. Keep the questions the "
            "customer actually raised (merge repeats), in their terms, and no people's names.",
            f"Company: {company}\n{cmp_line}\n\n## What the SE gave\n{questions_text[:60000]}\n\n"
            f"Return ```json {{\"questions\": [{{\"id\": \"Q1\", \"question\": \"the question, as a 'we' "
            f"question from {company}'s team\", \"searches\": [\"2-3 short web searches that would find the "
            f"answer in Tableau / Salesforce help\"]}}]}}``` with at most {MAX_QUESTIONS} questions.",
            raw_path=raw, effort="low", max_tokens=8000).get("questions", [])[:MAX_QUESTIONS]
        if not qs:
            raise SystemExit("Claude found no questions in that text. Paste the questions themselves.")
        progress(f"[questions] done: {len(qs)} found")
        found = research(qs, progress)
        save_json(path(slug, "qa_research.json"), found)
        progress(f"[research] done: {sum(1 for v in found.values() for p in v if p['text'])} pages read")
        progress("[draft] Claude is writing the answers")
        user = (f"Company: {company}\n{cmp_line}\nNames to keep off the page: {names}\nToday: {date.today().isoformat()}\n\n"
                "## The questions\n" + "\n".join(f"- {q['id']}: {q['question']}" for q in qs)
                + "\n\n## What the SE gave (for context; not a source of facts)\n" + questions_text[:20000]
                + "\n\n## Research excerpts (the only allowed facts)\n" + _excerpts(found))
        spec = llm.ask_json(system, user, raw_path=raw, effort="medium", max_tokens=32000)
    spec = _fixed(spec, inputs)
    errors, warnings = check(spec)
    if errors:
        progress(f"[draft] fixing {len(errors)} problem(s)")
        fix = (f"This page spec fails these checks. Fix every one, keep everything else:\n- "
               + "\n- ".join(errors + warnings) + f"\n\n```json\n{json.dumps(spec, indent=1)}\n```")
        spec = _fixed(llm.ask_json(system, fix, raw_path=raw, effort="low", max_tokens=32000), inputs)
        errors, warnings = check(spec)
    save_json(path(slug, "qa.json"), spec)
    save_json(path(slug, "qa_input.json"), {k: v for k, v in inputs.items()})
    progress("[draft] done")
    return {"spec": spec, "errors": errors, "warnings": warnings}


# ── Dataset and page ─────────────────────────────────────────────────────────

def rows(spec):
    """One row per question, checklist line and chart bar (Row Type), in AIO's fixed Q&A schema."""
    checked = spec.get("checked") or date.today().isoformat()
    blank = {"Item": "", "Left": "", "Right": "", "Chart Title": "", "Chart Display": "", "Chart Value": 0.0,
             "Item Order": 0, "Source": ""}
    out = []
    for n, q in enumerate(spec["questions"], 1):
        base = {"Question ID": q["id"], "Question Order": n, "Question": q["question"], "Context": q.get("context", ""),
                "Badge": q["badge"], "Tone": q.get("tone", "good"), "Note": q.get("note", "")}
        for i in range(MAX_BLOCKS):
            base[f"Block {i + 1}"] = (q.get("blocks") or [""] * MAX_BLOCKS)[i] if i < len(q.get("blocks") or []) else ""
        out.append({**base, **blank, "Row Type": "Question", "Source": "; ".join(q.get("sources", []))})
        for i, c in enumerate(q.get("checklist", []), 1):
            out.append({**base, **blank, "Row Type": "Checklist", "Item": c.get("item", ""), "Left": c.get("left", ""),
                        "Right": c.get("right", ""), "Item Order": i, "Source": c.get("source", "")})
        for i, c in enumerate(q.get("charts", []), 1):
            out.append({**base, **blank, "Row Type": "Chart", "Item": c.get("label", ""), "Chart Title": c.get("title", ""),
                        "Chart Display": c.get("display", ""), "Chart Value": float(c["value"]), "Item Order": i,
                        "Source": c.get("source", "")})
    for r in out:
        r["Last Verified"] = checked
    return out


def _f(caption, alias, fn=None):
    d = {"fieldCaption": caption, "fieldAlias": alias}
    if fn:
        d["function"] = fn
    return d


def _only(kind):
    return [{"field": {"fieldCaption": "Row Type"}, "filterType": "SET", "values": [kind]}]


def page(spec, logo_src):
    """(queries, app_js): the fixed Q&A page on the cards runtime, filled from the spec."""
    qs = spec["questions"]
    nb = len(spec["block_labels"])
    queries = {"questions": {"fields": [_f("Question ID", "qid"), _f("Question", "question"), _f("Context", "context"),
                                        _f("Badge", "badge"), _f("Tone", "tone"), _f("Note", "note")]
                             + [_f(f"Block {i + 1}", f"block_{i + 1}") for i in range(nb)]
                             + [_f("Question Order", "qorder", "MIN")],
                             "filters": _only("Question")}}
    has_check, has_chart = any(q.get("checklist") for q in qs), any(q.get("charts") for q in qs)
    if has_check:
        queries["checks"] = {"fields": [_f("Question ID", "qid"), _f("Item", "item"), _f("Left", "left"),
                                        _f("Right", "right"), _f("Item Order", "item_order", "MIN")],
                             "filters": _only("Checklist")}
    if has_chart:
        queries["charts"] = {"fields": [_f("Question ID", "qid"), _f("Chart Title", "chart_title"), _f("Item", "item"),
                                        _f("Chart Display", "chart_display"), _f("Chart Value", "chart_value", "SUM"),
                                        _f("Item Order", "item_order", "MIN")],
                             "filters": _only("Chart")}
    b = spec.get("brand") or {}
    opts = {"title": spec["title"], "subtitle": spec.get("subtitle", ""), "theme": spec.get("theme", "dark"),
            "brand": b.get("primary", "#1F6FEB"), "font": b.get("font_stack", SYSTEM_FONTS)}
    if opts["theme"] != "dark":
        opts.pop("theme")
    if logo_src:
        opts["logo"] = logo_src
    cards = {"id": "qid", "kicker": "qid", "title": "question", "quote": "context", "quoteMarks": False, "single": True,
             "badge": "badge", "tone": "tone", "order": "qorder", "note": "note", "summary": True, "open": qs[0]["id"],
             "blocks": [dict({"field": f"block_{i + 1}", "label": lbl}, **({"accent": True} if i == nb - 1 and nb > 1 else {}))
                        for i, lbl in enumerate(spec["block_labels"])]}
    cmp_ = spec.get("compare") or {}
    if has_check:
        cards["checklist"] = {"query": "checks", "match": "qid", "label": "item", "left": "left", "right": "right",
                              "leftLabel": cmp_.get("left", ""), "rightLabel": cmp_.get("right", ""), "order": "item_order"}
    if has_chart:
        cards["charts"] = {"query": "charts", "match": "qid", "group": "chart_title", "x": "item", "y": "chart_value",
                           "display": "chart_display", "order": "item_order"}
    head = json.dumps(opts, indent=2, ensure_ascii=False)[:-2]   # drop the closing brace: render goes inside
    app_js = (f"// {spec['company']} Q&A, built by AIO customer_qa.py from {spec.get('slug', '')}_qa.json\n"
              f"AIO.start({head},\n  render: function (app) {{\n"
              f"    var body = app.section({json.dumps(spec['headline'], ensure_ascii=False)}, "
              f"{json.dumps(spec.get('intro', ''), ensure_ascii=False)});\n"
              f"    app.cards(body, 'questions', {json.dumps(cards, indent=2, ensure_ascii=False)});\n  }}\n}});\n")
    return queries, app_js


# Stand-in for the Extensions API in the HTML file: answers the page's queries from rows baked into it
_SHIM = """window.tableau={extensions:{initializeAsync:function(){return Promise.resolve();},workbook:{getAllDataSourcesAsync:function(){return Promise.resolve([{name:'snapshot',queryAsync:function(b){
 var rs=ROWS.filter(function(r){return (b.filters||[]).every(function(f){return f.values.indexOf(String(r[f.field.fieldCaption]))>=0;});});
 var dims=b.fields.filter(function(f){return !f.function;}),g={},keys=[];
 rs.forEach(function(r){var k=dims.map(function(x){return r[x.fieldCaption];}).join('|');if(!g[k]){g[k]=[];keys.push(k);}g[k].push(r);});
 return Promise.resolve({data:keys.map(function(k){var grp=g[k],o={};b.fields.forEach(function(f){var v=grp.map(function(r){return Number(r[f.fieldCaption]);});
  o[f.fieldAlias]=!f.function?grp[0][f.fieldCaption]:f.function==='MIN'?Math.min.apply(null,v):f.function==='MAX'?Math.max.apply(null,v):v.reduce(function(a,c){return a+c;},0);});return o;})});
}}]);}}}};"""


def _logo(slug):
    for ext in ("png", "svg", "jpg", "webp"):
        p = os.path.join(demo_dir(slug), f"data_app_logo.{ext}")
        if os.path.exists(p):
            return p, ext
    return None, None


def export_html(slug, spec, data):
    """One self-contained HTML file (runtime, styles, logo and data inlined): opens offline, no login."""
    lp, ext = _logo(slug)
    logo = None
    if lp:
        mime = {"svg": "image/svg+xml", "jpg": "image/jpeg"}.get(ext, f"image/{ext}")
        logo = f"data:{mime};base64," + base64.b64encode(open(lp, "rb").read()).decode()
    queries, app_js = page(spec, logo)
    css = open(os.path.join(RUNTIME, "aio.css"), encoding="utf-8").read()
    js = open(os.path.join(RUNTIME, "aio.js"), encoding="utf-8").read()
    doc = (f"<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
           f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
           f"<title>{htmlmod.escape(spec['title'])}</title><style>{css}</style></head>\n<body><div id=\"app\"></div>\n"
           f"<script>var ROWS={json.dumps(data, ensure_ascii=False)};{_SHIM}</script>\n<script>{js}</script>\n"
           f"<script>window.AIO_QUERIES={json.dumps(queries, ensure_ascii=False)};</script>\n<script>{app_js}</script>\n"
           "</body></html>\n")
    name = re.sub(r"[^A-Za-z0-9]+", "_", spec["title"]).strip("_") + ".html"
    out = os.path.join(demo_dir(slug), name)
    with open(out, "w", encoding="utf-8") as f:
        f.write(doc)
    return out


def picture(html_file, png_file):
    """Picture of the HTML page with the first card open, and any page errors (Playwright's Chromium)."""
    import deps
    if not deps.browser_ready(log=lambda m: None).get("ok"):
        return None, ["Playwright's Chromium isn't available, so no picture was taken"]
    from playwright.sync_api import sync_playwright
    errs = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1300, "height": 900})
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("file://" + os.path.abspath(html_file))
        pg.wait_for_selector(".aio-card", timeout=15000)
        pg.wait_for_timeout(1200)
        pg.screenshot(path=png_file, full_page=True)
        b.close()
    return png_file, errs


# ── Tableau Cloud ────────────────────────────────────────────────────────────

def publish_cloud(slug, spec, data, profile, project_id):
    """Publish the dataset as a datasource and the page as a Tableau Cloud data app (dataapps.cloud packaging).
    Refuses to overwrite a datasource or workbook of the same name that this build didn't create."""
    import pandas as pd
    import tableauserverclient as TSC
    from dataapps import cloud, common as C
    from tdsx_builder import build_hyper_with_date
    qcp = load_json(path(slug, "qa_checkpoint.json"), {})
    ds_name, title = f"{spec['company']} Q&A Data", spec["title"]
    site = cloud.Site(profile)
    try:
        if not cloud.packages_allowed(site):
            raise SystemExit("Packages are turned off on this site, so the app can't render. A site admin turns them "
                             "on in Settings → Packages → Allow Packages. The HTML file is ready either way.")
        for d in TSC.Pager(site.server.datasources):
            if d.project_id == project_id and d.name == ds_name and d.id != qcp.get("datasource_id"):
                raise SystemExit(f"The project already has a datasource named \"{ds_name}\" that this build didn't "
                                 "create. Pick another project or change `company`.")
        for w in TSC.Pager(site.server.workbooks):
            if w.project_id == project_id and w.name == title and w.id not in qcp.get("created_workbooks", []):
                raise SystemExit(f"The project already has a workbook named \"{title}\" that this build didn't "
                                 "create. Change `title` or pick another project.")
        hp = path(slug, "qa.hyper")
        build_hyper_with_date(pd.DataFrame(data), "Last Verified", hp)
        ds = site.server.datasources.publish(TSC.DatasourceItem(project_id=project_id, name=ds_name), hp,
                                             TSC.Server.PublishMode.Overwrite)
        qcp.update({"profile": profile, "project_id": project_id, "datasource_id": ds.id, "datasource": ds_name})
        save_json(path(slug, "qa_checkpoint.json"), qcp)
        lp, ext = _logo(slug)
        queries, app_js = page(spec, f"src/logo.{ext}" if lp else None)
        problems = cloud.check_app(site, cloud.ds_profile(site, ds.id, {}), queries, app_js)
        if problems:
            raise SystemExit("The page's queries failed against the datasource:\n- " + "\n- ".join(problems))
    finally:
        site.close()
    cp = C.load_cp(slug, "cloud")
    if cp.get("datasource_id") and cp["datasource_id"] != ds.id:
        cp = {}
    cp.update({"profile": profile, "datasource_id": ds.id, "project_id": project_id, "title": title,
               "app": {"queries": queries, "app_js": app_js,
                       "summary": f"{len(spec['questions'])} expandable questions for {spec['company']}."}})
    C.save_cp(slug, "cloud", cp)
    cp = cloud.build(profile, ds.id, project_id, slug=slug, repackage=True)
    qcp.setdefault("created_workbooks", [])
    if cp.get("workbook_id") and cp["workbook_id"] not in qcp["created_workbooks"]:
        qcp["created_workbooks"].append(cp["workbook_id"])
    qcp.update({"url": cp.get("url"), "image": os.path.basename(cp.get("image") or "")})
    save_json(path(slug, "qa_checkpoint.json"), qcp)
    return qcp


def build(slug, profile=None, project_id=None):
    spec = load_json(path(slug, "qa.json"))
    if not spec:
        raise SystemExit(f"No spec at demos/{slug}/{slug}_qa.json")
    spec["slug"] = slug
    if not spec.get("brand"):
        spec["brand"] = load_json(path(slug, "qa_brand.json"), {}) or {}
    errors, warnings = check(spec)
    for w in warnings:
        print(f"  warning: {w}")
    if errors:
        raise SystemExit("The spec has errors:\n- " + "\n- ".join(errors))
    data = rows(spec)
    import pandas as pd
    pd.DataFrame(data).to_csv(path(slug, "qa.csv"), index=False)
    html_file = export_html(slug, spec, data)
    png, errs = picture(html_file, path(slug, "qa.png"))
    result = {"html": html_file, "picture": png, "page_errors": errs, "warnings": warnings}
    qcp = load_json(path(slug, "qa_checkpoint.json"), {})
    qcp.update({"html": os.path.basename(html_file), "picture": os.path.basename(png) if png else "",
                "built": date.today().isoformat()})
    save_json(path(slug, "qa_checkpoint.json"), qcp)
    if profile and project_id:
        qcp = publish_cloud(slug, spec, data, profile, project_id)
        result.update({"url": qcp.get("url"), "cloud_picture": qcp.get("image")})
    print("RESULT " + json.dumps(result))
    return result


def remove(slug):
    """Delete the workbook(s) and datasource this slug published. Nothing else on the site is touched."""
    import tableauserverclient as TSC  # noqa: F401  (the Site helper needs it loaded)
    from dataapps import cloud
    qcp = load_json(path(slug, "qa_checkpoint.json"), {})
    if not qcp.get("profile"):
        raise SystemExit(f"Nothing published for demos/{slug}.")
    site = cloud.Site(qcp["profile"])
    try:
        for wid in qcp.get("created_workbooks", []):
            try:
                site.server.workbooks.delete(wid)
                print(f"Deleted workbook {wid}")
            except Exception as e:
                print(f"Couldn't delete workbook {wid}: {e}")
        if qcp.get("datasource_id"):
            try:
                site.server.datasources.delete(qcp["datasource_id"])
                print(f"Deleted datasource {qcp.get('datasource')}")
            except Exception as e:
                print(f"Couldn't delete datasource: {e}")
    finally:
        site.close()
    for k in ("created_workbooks", "datasource_id", "url", "image"):
        qcp.pop(k, None)
    save_json(path(slug, "qa_checkpoint.json"), qcp)
    cpf = os.path.join(demo_dir(slug), f"{slug}_data_app_cloud.json")
    if os.path.exists(cpf):
        os.remove(cpf)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Customer Q&A pages (/customer-qa)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("brand")
    b.add_argument("--slug", required=True)
    b.add_argument("--company", required=True)
    b.add_argument("--url", required=True)
    c = sub.add_parser("check")
    c.add_argument("--slug", required=True)
    bd = sub.add_parser("build")
    bd.add_argument("--slug", required=True)
    bd.add_argument("--profile")
    bd.add_argument("--project")
    d = sub.add_parser("draft")
    d.add_argument("--slug", required=True)
    d.add_argument("--company", required=True)
    d.add_argument("--questions-file", help="a text file with the questions, notes or transcript")
    d.add_argument("--questions", default="", help="the questions as text")
    d.add_argument("--compare", default="", help='the two sides, e.g. "Tableau Server|Tableau Cloud" (blank: none)')
    d.add_argument("--exclude", default="", help="names to keep off the page, comma-separated")
    d.add_argument("--theme", default="dark", choices=["dark", "light"])
    d.add_argument("--feedback", default="", help="revise the current spec")
    r = sub.add_parser("remove")
    r.add_argument("--slug", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "brand":
        print(json.dumps(brand(a.slug, a.company, a.url), indent=2))
    elif a.cmd == "check":
        spec = load_json(path(a.slug, "qa.json"))
        if not spec:
            raise SystemExit(f"No spec at demos/{a.slug}/{a.slug}_qa.json")
        if not spec.get("brand"):
            spec["brand"] = load_json(path(a.slug, "qa_brand.json"), {}) or {}
        errors, warnings = check(spec)
        print(json.dumps({"errors": errors, "warnings": warnings}, indent=2))
        sys.exit(1 if errors else 0)
    elif a.cmd == "build":
        if bool(a.profile) != bool(a.project):
            raise SystemExit("Tableau Cloud needs both --profile and --project (or neither for the HTML only).")
        build(a.slug, a.profile, a.project)
    elif a.cmd == "draft":
        text = open(a.questions_file, encoding="utf-8").read() if a.questions_file else a.questions
        out = draft(a.slug, a.company, text, a.compare.split("|") if a.compare else [], a.exclude.split(","), a.theme,
                    a.feedback, progress=lambda m: print(m, flush=True))
        print("RESULT_JSON " + json.dumps({"errors": out["errors"], "warnings": out["warnings"],
                                           "questions": len(out["spec"].get("questions", []))}), flush=True)
        sys.exit(1 if out["errors"] else 0)
    elif a.cmd == "remove":
        remove(a.slug)


if __name__ == "__main__":
    main()
