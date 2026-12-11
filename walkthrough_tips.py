"""Presenter guidance for the HTML walkthroughs (Pulse Click Path, Concierge Prompts).

Pure text, no org calls. `builder.generate_walkthrough` and `builder.concierge_section_html`
call these so every walkthrough gets the same story-arc note, a "Before you start" and an
"If it doesn't show" line per step, and a presenter tips section. `speakable_problems()` checks
a talk-track line (close-loop `Say:`) for things a voice or presenter stumbles on.

Ideas adapted from salesforce-internal/demo-video-producer (script-format.md, SKILL.md).
"""
import html as _html
import re

SECONDS_PER_STEP = 90   # a drill step: ask, read the answer, point at the chart

ARC = ("What's wrong", "Where it's worst", "Why", "Who is at risk", "What to do")

# step kind -> (before you start, if it doesn't show). Kind comes from the step title.
_PULSE = {
    "opening": (
        "Open the metric group on the Year to Date filter (Pulse defaults to Month to Date for every new viewer).",
        "A metric with no sparkline means Pulse is still indexing the datasource. Wait a few minutes, or refresh the dates with /refresh-dates if the demo is a week old.",
    ),
    "drill": (
        "Start from the metric you just showed. Filter in place; don't reload the page.",
        "If the filter list is empty, the dimension isn't on the metric's allowed dimensions. Re-run the Pulse phase of the build.",
    ),
    "root": (
        "Switch metrics from the same filtered view so the segment stays selected.",
        "If the decline looks flat, set the time filter to Year to Date: the lag only shows over a longer window.",
    ),
    "leading": (
        "Keep the same segment selected and compare this metric's start of decline with the primary metric.",
        "If both metrics move together, point at the sparkline's first dip. This one moves first by design.",
    ),
    "counter": (
        "Clear the segment filter first so the audience sees the overall picture, then switch metric.",
        "If the metric also declines, it's the wrong counter-trend. Check the story's counter-trend metric in the checkpoint.",
    ),
    "at_risk": (
        "Filter to the worst segment from the earlier drill, then break down by the finest dimension.",
        "If no entity stands out, widen the time filter; the at-risk group shows most over a full year.",
    ),
    "summary": (
        "Return to the overall metric. Say the three findings in order: what, where, why.",
        "Nothing to show here. If an earlier step failed, skip it and say what the audience would have seen.",
    ),
}

_CONCIERGE = {
    "opening": (
        "Open the dashboard first (the picture above shows it), then open Concierge from the same workspace.",
        "A 404 or 'unavailable' answer means Concierge isn't on for the org. Use My Demos → Retry Concierge once it is.",
    ),
    "drill": (
        "Ask in the same conversation so Concierge keeps the segment from the last answer.",
        "If the answer names a different segment than the walkthrough, read the 'Check before presenting' note and re-ask live.",
    ),
    "root": (
        "Ask in the same conversation, still on the worst segment.",
        "If Concierge asks a question back, the business preferences didn't deploy. Paste them from the Business Preferences (SDM) section.",
    ),
    "counter": (
        "Ask without naming a segment, so the answer covers the whole business.",
        "If every segment shows a decline, the counter-trend metric didn't rise. Ask for the metric by name instead.",
    ),
    "at_risk": (
        "Ask about the finest dimension and let the audience pick one name from the answer.",
        "If the list is long, add 'top five' to the question.",
    ),
}

TIPS = (
    "Never open the same page twice. A second load of a page you're already on shows as a flicker in front of the audience.",
    "Set the app or workspace context first, before the audience arrives, so the right navigation and agent are present.",
    "Show the view whose number matches your story. If a tab shows a conflicting small count, switch tabs.",
    "AI answers take 15 to 90 seconds. Keep talking through the setup while you wait; don't sit in silence or re-ask.",
    "Spend the most time on the answer to 'where is it worst' and on the named at-risk example. Move quickly through the rest.",
    "Name the product feature when it does the work: say 'Concierge' or 'Pulse', not 'the AI'.",
)


def _kind(title):
    t = title.lower()
    if t.startswith("opening"):
        return "opening"
    if t.startswith("root cause"):
        return "root"
    if t.startswith("leading"):
        return "leading"
    if t.startswith("counter"):
        return "counter"
    if t.startswith("at-risk") or t.startswith("at risk"):
        return "at_risk"
    if t.startswith("action") or t.startswith("summary"):
        return "summary"
    if t.startswith("drill"):
        return "drill"
    return ""


def step_extras(title, platform):
    """('Before you start', "If it doesn't show") for a step title, or None."""
    return (_PULSE if platform == "pulse" else _CONCIERGE).get(_kind(title))


def extras_html(title, platform):
    """The two extra paragraphs for a step's card, as one HTML string ('' for an unknown step)."""
    ex = step_extras(title, platform)
    if not ex:
        return ""
    e = _html.escape
    return (f"<p><b>Before you start:</b> {e(ex[0])}</p>"
            f"<p><b>If it doesn't show:</b> {e(ex[1])}</p>")


def estimate_minutes(n_steps):
    """Rough runtime for a walkthrough of n steps, in whole minutes (at least 2)."""
    return max(2, round(n_steps * SECONDS_PER_STEP / 60))


def arc_html(n_steps):
    """Story-arc note and runtime, shown under a click path's intro."""
    e = _html.escape
    return ("<p class='subtitle'><b>Story arc:</b> " + " &rarr; ".join(e(a) for a in ARC)
            + f". About {estimate_minutes(n_steps)} minutes. Slow down on the answer to where it's worst "
            "and on the named at-risk example; move quickly through the rest.</p>")


def tips_html():
    """The 'Presenter Tips' section as a list of HTML strings."""
    e = _html.escape
    return ["<h1>Presenter Tips</h1>",
            "<ul>" + "".join(f"<li>{e(t)}</li>" for t in TIPS) + "</ul>"]


# ── speakable check ──────────────────────────────────────────────────────────

MAX_WORDS = 60
_SYMBOL_NUMBER = re.compile(r"(\$\s?\d[\d,.]*\s?[KkMmBb]\b|\b\d{1,2}/\d{1,2}\b|\bFY\d{2}\b)")
_ACRONYM = re.compile(r"\b[A-Z]{3,}\b")
_ALLOWED_ACRONYMS = {"AI", "CRM", "SDM", "API", "KPI", "YTD", "CSV", "SLA", "NPS", "CSAT", "ROI"}


def speakable_problems(text):
    """What would trip up a presenter reading `text` aloud (or a voice reading it). Empty list = fine."""
    plain = re.sub(r"<[^>]+>", "", _html.unescape(text or "")).strip()
    problems = []
    words = len(plain.split())
    if words > MAX_WORDS:
        problems.append(f"{words} words (aim for {MAX_WORDS} or fewer per line)")
    for m in _SYMBOL_NUMBER.finditer(plain):
        problems.append(f"'{m.group(0)}' reads badly aloud; write it out")
    for m in _ACRONYM.finditer(plain):
        if m.group(0) not in _ALLOWED_ACRONYMS:
            problems.append(f"'{m.group(0)}' may be read as a word; spell it out or respell it")
    if re.search(r"\b(e\.g\.|i\.e\.|vs\.?)\s", plain) or re.search(r"[()&]", plain) or "/" in plain.replace("//", ""):
        problems.append("contains symbols or shorthand (slash, parentheses, &, e.g., vs.)")
    return problems
