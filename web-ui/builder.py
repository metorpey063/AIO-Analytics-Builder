"""
AIO Analytics Builder — Web UI Build Orchestrator
Runs the full build pipeline in a background thread with SSE progress updates.
"""

import csv
import io
import json
import os
import random
import re
import sys
import threading
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

from dateutil.relativedelta import relativedelta

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from viz_templates import is_percent_metric, metric_unit
import walkthrough_tips

TODAY = date.today()

pd = None  # lazy — imported on first use by _pd()

def _pd():
    """Lazy-import pandas (and numpy). Only called by data gen / build, not story gen."""
    global pd
    if pd is None:
        import pandas as _pandas
        pd = _pandas
    return pd

SYSTEM_DIM_BASES = {"cdp_sys_sourceversion", "datasource", "datasourceobject",
                    "kq_record_id", "record_id", "entity_id", "data_source",
                    "data_source_object", "day_offset"}

SENTIMENT_MAP = {"up_is_good": "SentimentTypeUpIsGood", "up_is_bad": "SentimentTypeUpIsBad"}


def story_ordered(dim_keys, story_config):
    """Sort SDM dimension base names into the story's dimension order.

    The data generator puts the signal on story dimension 0 (the culprit), so
    charts that take "the first dimension" must get that one. SDM order is
    arbitrary — it put e.g. academic_program first and every trend line was flat.
    """
    order = [clean_field_name(d) for d in story_config.get("dimensions", [])]
    return sorted(dim_keys, key=lambda k: order.index(k) if k in order else len(order))


def schema_field_names(story_config, metric_config):
    """Sorted Data Cloud field names a build's fact schema has (order-independent)."""
    names = ["Record ID", "Date", "Day_Offset", "Entity ID"]
    names += list(story_config.get("dimensions", [])) + [mc["label"] for mc in metric_config]
    return sorted({clean_field_name(n).lower() for n in names})


def schema_signature(story_config, metric_config):
    """Short hash of the fact schema's field list; changes when metrics or dimensions change."""
    import hashlib
    return hashlib.sha1("|".join(schema_field_names(story_config, metric_config)).encode()).hexdigest()[:6]


_PLATFORM_FIELDS = ("datasourceid", "datasourceobjectid")   # injected by Data Cloud, never ours


def _existing_field_names(schema):
    return sorted({str(f.get("name", "")).lower() for f in schema.get("fields", [])
                   if str(f.get("name", "")).lower() not in _PLATFORM_FIELDS
                   and not str(f.get("name", "")).lower().startswith(("cdp_sys", "kq_"))})


SCHEMA_NAME_MAX = 40   # Data Cloud names the stream {connector}_{schema}_{HASH8}; at 80 characters it fails


def short_schema_name(slug):
    """The connector schema name for a demo: its slug, shortened to 32 characters (+ a hash of the whole
    slug, so two long slugs never share a schema) so the variant and retry suffixes stay under
    SCHEMA_NAME_MAX. "Describe it" slugs run to 48 characters, and the stream name Data Cloud built from
    one ('analytics_builder_demo_university_of_missouri_the_use_case_is_focused_o_EDD6AC7A', 80) failed
    with 400 INTERNAL_ERROR "Unable to create a data-stream"."""
    import hashlib
    name = re.sub(r"[^a-z0-9_]", "", slug.replace("-", "_")).strip("_")   # as before, so short names are unchanged
    if len(name) <= 32:
        return name
    return f"{name[:25].rstrip('_')}_{hashlib.sha1(name.encode()).hexdigest()[:6]}"


def pick_schema_name(base_name, field_names, existing_schemas):
    """(schema name to use, whether it already exists on the connector).

    A connector schema can't be edited safely (reserved-field rules), and one registered by an
    earlier build of this demo may have other metrics and dimensions. Reusing it by name alone
    left the SDM with the old fields and no rows. So: reuse `base_name` only when its fields are
    exactly this build's; otherwise use `{base_name}_{hash of the field list}`, which is the same
    name every time for the same fields.
    """
    by_name = {s.get("name"): s for s in existing_schemas if isinstance(s, dict)}
    wanted = sorted(n.lower() for n in field_names)
    if base_name not in by_name:
        return base_name, False
    if _existing_field_names(by_name[base_name]) == wanted:
        return base_name, True
    import hashlib
    variant = f"{base_name}_{hashlib.sha1('|'.join(wanted).encode()).hexdigest()[:6]}"
    return variant, variant in by_name   # its name carries the field hash, so same name = same fields


def clean_field_name(name):
    """Sanitize a column/field name for Data Cloud: lowercase, alphanumeric + underscores,
    X-prefix for digit-leading names, strip reserved prefixes, max 40 chars.
    Used by BOTH schema registration AND CSV ingest rename — must be identical."""
    clean = re.sub(r"[^a-z0-9_]", "", name.lower().replace(" ", "_"))
    clean = re.sub(r"_+", "_", clean).strip("_")
    if clean and clean[0].isdigit():
        clean = "X" + clean
    for prefix in ("salesforce_", "tableau_", "data_cloud_", "sfdc_"):
        if clean.startswith(prefix):
            clean = clean[len(prefix):]
    if len(clean) > 40:
        truncated = clean[:40]
        last_us = truncated.rfind("_", 0, 38)
        clean = truncated[:last_us] if last_us > 20 else truncated.rstrip("_")
    return (clean if clean else "field")


def _find_measurement(mc, mmap):
    """Robustly match a metric config entry to a measurement_map key.

    Tries, in order:
    1. Exact match on mc["field"]
    2. Sanitized label (hyphens removed, lowered)
    3. X-prefixed sanitized label (for digit-leading names)
    4. clean_field_name(label) — the same sanitizer used by data gen
    5. clean_field_name(field) — in case field has chars data gen stripped
    6. Substring match — sanitized field is a substring of a key or vice versa
    7. Suffix-stripped match — remove _rate, _score, _index, _pct, _count, _total, _ratio, _average, _percent and compare
    8. Fuzzy word overlap (original logic) — label words vs key words
    9. Last resort — clean_field_name(label) against keys
    Returns the measurement apiName or None.
    """
    field_key = mc["field"]
    label = mc.get("label", "")
    label_key = re.sub(r"[^a-z0-9_]", "", label.lower().replace(" ", "_").replace("-", ""))

    # 1-3: exact lookups
    result = mmap.get(field_key) or mmap.get(label_key) or mmap.get(f"X{label_key}")
    if result:
        return result

    # 4-5: clean_field_name produces the same output as data gen's column sanitizer
    cfn_label = clean_field_name(label)
    cfn_field = clean_field_name(field_key)
    result = mmap.get(cfn_label) or mmap.get(cfn_field)
    if result:
        return result

    # Build all candidate keys to try against measurement_map keys
    candidates = {field_key, label_key, cfn_label, cfn_field}
    # Also try with underscores fully removed (handles "six_year" vs "sixyear")
    candidates.add(field_key.replace("_", ""))
    candidates.add(label_key.replace("_", ""))
    candidates.add(cfn_label.replace("_", ""))
    candidates.add(cfn_field.replace("_", ""))

    # 6: substring match — candidate is a substring of a key or vice versa
    for mk, mv in mmap.items():
        mk_no_us = mk.replace("_", "")
        for cand in candidates:
            if not cand:
                continue
            if cand in mk or mk in cand or cand in mk_no_us or mk_no_us in cand:
                return mv

    # 7: suffix-stripped match — strip common metric suffixes and compare
    SUFFIXES = ("_rate", "_score", "_index", "_pct", "_count", "_total",
                "_ratio", "_average", "_percent", "_number")
    def strip_suffixes(s):
        for sfx in SUFFIXES:
            if s.endswith(sfx):
                s = s[:-len(sfx)]
        return s

    stripped_candidates = {strip_suffixes(c) for c in candidates if c}
    stripped_candidates.discard("")
    for mk, mv in mmap.items():
        mk_stripped = strip_suffixes(mk)
        mk_stripped_no_us = mk_stripped.replace("_", "")
        for sc in stripped_candidates:
            sc_no_us = sc.replace("_", "")
            if sc == mk_stripped or sc_no_us == mk_stripped_no_us:
                return mv
            # Also try substring on stripped versions
            if sc in mk_stripped or mk_stripped in sc or sc_no_us in mk_stripped_no_us or mk_stripped_no_us in sc_no_us:
                return mv

    # 8: fuzzy word overlap (original logic)
    label_words = set(label.lower().replace("-", " ").split())
    if label_words:
        for mk, mv in mmap.items():
            mk_words = set(mk.lower().replace("_", " ").split())
            if len(label_words & mk_words) >= max(2, len(label_words) - 1):
                return mv

    return None


def trend_window_months(story_config):
    """Months to compare when asking "how is it trending". Matches the signal's
    onset: a 3-month decline compared 6-vs-6 months averages out to almost
    nothing, and Concierge reported a 30%→23% drop as "stable"."""
    return max(2, abs(int(story_config.get("signal_onset", -3))))


def generate_business_preferences(company, story_config, metric_config, dim_values, answer_style=True):
    """Generate atomic '# ' prefixed business preference lines for Concierge.
    answer_style=False leaves out the lines about how to shape the answer (Tableau Cloud's workbook business
    preferences don't support them).

    These are intent-driven instructions that map how the company talks about
    their data to how Concierge should query it — resolving ambiguity, setting
    default behaviors, and mapping business jargon to data operations.
    """
    lines = []
    dims = story_config.get("dimensions", [])
    lead = metric_config[0] if metric_config else {}
    lead_label = lead.get("label", "the primary metric")
    supporting = [mc for mc in metric_config[1:4]]
    # The counter-trend is the one the story's signal_plan names (the data makes it rise). The first "up is good"
    # metric used to stand in for it, which was often the lead metric itself ("Guest Satisfaction trends opposite")
    named = ((story_config.get("signal_plan") or {}).get("counter_trend_metric") or "").strip().lower()
    counter = [mc for mc in metric_config if named and mc.get("label", "").strip().lower() == named]

    # --- Jargon and ambiguity resolution ---
    up_bad = [mc for mc in metric_config if mc.get("sentiment") == "up_is_bad"]
    up_good = [mc for mc in metric_config if mc.get("sentiment") == "up_is_good"]
    if up_bad:
        worst_names = " or ".join(f"'{mc['label']}'" for mc in up_bad[:3])
        lines.append(f"# 'Worst performing' or 'worst' means the highest value for {worst_names} — higher is worse for these metrics.")
    if up_good:
        best_names = " or ".join(f"'{mc['label']}'" for mc in up_good[:3])
        lines.append(f"# 'Best performing' or 'strongest' means the highest value for {best_names} — higher is better for these metrics.")
    if lead:
        lines.append(f"# When a user asks about 'performance' or 'how things are going', use {lead_label} as the primary measure.")

    # --- Default query behaviors ---
    if dims:
        lines.append(f"# When asked about performance, always include {dims[0]} in the breakdown.")
    if len(dims) >= 2:
        lines.append(f"# When comparing across {dims[0].lower()}, also show {dims[1].lower()} as a secondary grouping.")
    for d in dims[:4]:
        vals = dim_values.get(d, [])
        if vals:
            lines.append(f"# When asked about {d.lower()}, the valid values are: {', '.join(vals[:8])}.")

    # --- Metric relationships and drill paths ---
    if supporting:
        lines.append(f"# When asked 'why' {lead_label.lower()} is changing, look at {supporting[0]['label']} first — it is the leading indicator.")
    if len(supporting) >= 2:
        lines.append(f"# When asked about downstream impact, show {supporting[1]['label']} — it is the consequence metric.")
    if counter:
        lines.append(f"# {counter[0]['label']} trends in the opposite direction from the other metrics — use it as the benchmark when asked 'is everything declining'.")

    # --- Company-specific jargon ---
    overview = story_config.get("company_overview", "")
    if overview:
        first_sentence = overview.split(".")[0].strip() + "."
        if first_sentence.lower().startswith(company.lower()):   # "Virgin Voyages is ..." already names it
            lines.append(f"# {first_sentence}")
        else:
            lines.append(f"# {company} is {first_sentence[0].lower() + first_sentence[1:]}")

    # --- Sorting and display defaults ---
    if lead:   # worst first: highest when higher is worse, lowest when higher is better
        order = "descending" if lead.get("sentiment") == "up_is_bad" else "ascending"
        lines.append(f"# When ranking or sorting {dims[0].lower() if dims else 'segments'}, sort by {lead_label} {order} — worst first.")
    n = trend_window_months(story_config)
    lines.append(f"# When asked about trends or changes, default to the last {n} months compared to the prior {n} months.")
    if len(metric_config) >= 2:
        lines.append(f"# When asked to 'summarize' or 'give an overview', show {lead_label} and {metric_config[1]['label']} together.")

    # --- Answer style ---
    if answer_style:
        lines.append("# Always lead with the answer, then supporting data. Never open with a question back to the user.")
        lines.append("# When showing numbers, include both the value and the period-over-period change.")

    return "\n".join(lines)


WORKBOOK_BP_MAX_PREFS, WORKBOOK_BP_MAX_CHARS = 50, 8000


def workbook_business_preferences(company, story_config, metric_config, dim_values):
    """Business preferences for a Tableau Cloud workbook (Tableau Agent → Dashboard Q&A), as the .md file its
    upload takes: one `# ` line per preference, at most 50 preferences or 8,000 characters (Tableau cuts the rest).
    There's no API to attach it, so the walkthrough says where to upload it."""
    lines = generate_business_preferences(company, story_config, metric_config, dim_values,
                                          answer_style=False).split("\n")
    out, size = [], 0
    for line in lines[:WORKBOOK_BP_MAX_PREFS]:
        if size + len(line) + 1 > WORKBOOK_BP_MAX_CHARS:
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# Progress helper
# ---------------------------------------------------------------------------

# Each build writes its own log file. The path travels with the build's progress channel
# (`q.log_file`), with the build's thread as a fallback for callers that pass a plain queue.
# It used to be one module global, so with two builds running, both wrote to the log of
# whichever started last.
_build_log = threading.local()


def start_build_log(q, path, header):
    """Create a build's log file and attach it to that build's progress channel and thread. The previous run's log
    is kept as <name>.prev.log: a rebuild used to overwrite the only record of why the first run skipped a step."""
    if os.path.exists(path):
        try:
            os.replace(path, path[:-4] + ".prev.log" if path.endswith(".log") else path + ".prev")
        except OSError:
            pass
    with open(path, "w") as f:
        f.write(header)
    _build_log.path = path
    try:
        q.log_file = path
    except AttributeError:      # a queue object that can't carry attributes: the thread still has the path
        pass


def _log_path_for(q):
    path = getattr(q, "log_file", None)
    return path if isinstance(path, str) else getattr(_build_log, "path", None)


def progress(q, stage, message, pct=-1):
    if q:
        q.put({"stage": stage, "message": message, "pct": pct})
    path = _log_path_for(q)
    if path:
        try:
            with open(path, "a") as f:
                f.write(f"[{stage}] {message}\n")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Story + metric generation via Claude API
# ---------------------------------------------------------------------------

STORY_SYSTEM_PROMPT = """You are a data analytics demo designer for Tableau and Salesforce.
Given a company name, industry, use case, audience, and optional notes, generate a complete demo configuration.

CRITICAL RULES:
- ALWAYS return valid JSON. Never ask clarifying questions. Never explain or discuss.
- If the user references a prior demo or existing work, infer reasonable defaults from the company name, industry, and use case — do NOT ask for more information.
- If details are vague, make your best judgment and generate a complete configuration.
- Your entire response must be a single JSON object. No text before or after it.

If ANY of the user fields are empty or vague (industry, use case, audience), infer the best fit from the company name and fill them in. Include a "suggestions" object with your inferred values so the UI can auto-populate empty fields.

Return ONLY valid JSON with this exact structure:
{
  "suggestions": {
    "industry": "inferred industry if user left it blank",
    "use_case": "inferred use case if user left it blank",
    "audience": "inferred audience if user left it blank"
  },
  "company_overview": "2-3 sentences about the company: what they do, their scale, market position, and operating model",
  "products_services": ["Product/service line 1", "Product/service line 2", "Product/service line 3"],
  "territories_regions": ["Region or territory 1", "Region or territory 2", "Region or territory 3"],
  "key_kpis": ["Industry KPI 1 they likely track", "Industry KPI 2", "Industry KPI 3"],
  "strategic_initiatives": ["Current initiative or priority 1", "Initiative 2"],
  "story_summary": "3-5 sentence narrative: what is happening (the problem), where it's concentrated (segment), what's causing it (root cause), and the counter-trend that masks it. This is the demo story the presenter will walk through.",
  "signal_description": "1-2 sentences describing the engineered data signal: which metric declines, when it starts, where it's worst, and what the counter-trend is",
  "signal_plan": {
    "culprit": {"dimension": "Region", "value": "West"},
    "culprit_detail": {"dimension": "Category", "value": "Enterprise"},
    "counter_trend_metric": "Exact label of the metric that improves while the others decline",
    "onset_months_ago": 6
  },
  "audience_context": "1 sentence: who the audience is and what decision this demo helps them make",
  "dimensions": ["Region", "Department", "Category", "Segment"],
  "dimension_values": {
    "Region": ["Northeast", "West", "South", "Midwest"],
    "Department": ["Sales", "Engineering", "Operations"],
    "Category": ["Enterprise", "Mid-Market", "SMB"],
    "Segment": ["Premium", "Standard", "Basic"]
  },
  "metric_config": [
    {
      "label": "Revenue Growth Rate",
      "field": "revenue_growth_rate",
      "agg": "Average",
      "description": "Measures period-over-period revenue change",
      "why_it_matters": "Indicates business health trajectory",
      "singular": "revenue growth rate",
      "plural": "revenue growth rates",
      "sentiment": "up_is_good",
      "pulse_agg": "AGGREGATION_AVERAGE",
      "is_primary": true,
      "unit": "percent",
      "base_range": [0.05, 0.12]
    }
  ]
}

Rules:
- Generate 6 metrics. 1-2 should be primary (is_primary: true) with strong signal, rest are supporting.
- Primary metrics show the "uh oh" moment. Supporting metrics explain why or show consequences.
- Include at least one counter-trend metric (one that improves while others decline).
- signal_plan MUST match story_summary and signal_description exactly: "culprit" is the dimension + value where the decline is worst (the dimension must be one of "dimensions", the value one of its "dimension_values"); "culprit_detail" is the second dimension + value the presenter drills into within the culprit (a different dimension); "counter_trend_metric" is the exact label of the counter-trend metric; "onset_months_ago" is how many months ago the decline started (2-9). The data is generated from signal_plan — if the prose names a different segment, the demo contradicts itself.
- Generate at least 4 dimensions to support dashboard filters. Include one "where" (Region, Location), one "what" (Category, Type), one "who" (Team, Rep), and one "segment" (Size Band, Tier).
- CRITICAL: "dimension_values" MUST contain 3-6 specific, realistic values per dimension that match the company's actual business. For a university: real college names ("College of Engineering", "College of Arts & Sciences"), real cohort types ("First-Generation", "Pell-Eligible"), real programs. For a company: real product lines, real regions they operate in, real customer segments. NEVER use numbered placeholders ("Region 1", "College 1") or single-letter labels ("A", "B"). The demo audience will see these values — they must be recognizable.
- Field names use snake_case with no spaces. Keep field names SHORT — max 35 characters.
- Metric LABELS should be short and business-focused (max 5 words). Example: "Client Retention Rate" not "Salesforce CRM Client Retention Tracking Rate".
- Sentiment: "up_is_good" or "up_is_bad". Use "up_is_good" when high values are desirable (retention, satisfaction, utilization). Use "up_is_bad" when high values are undesirable (readmission rate, churn rate, error rate).
- base_range: realistic [min, max] decimal range for the metric's starting value BEFORE the signal. Examples: readmission rate [0.10, 0.16], retention rate [0.80, 0.92], satisfaction score [0.70, 0.88], churn rate [0.03, 0.08], utilization rate [0.55, 0.75]. This MUST match the real-world scale of the metric.
- CRITICAL: Metrics must be about the CUSTOMER'S BUSINESS, not about Salesforce/Tableau platform features. If uploaded documents mention Salesforce reports, dashboards, or platform features, IGNORE those — focus on the customer's industry KPIs (revenue, retention, efficiency, satisfaction, etc.).
- All metrics should be rates/averages stored as decimals (0.0-1.0 range) OR flow metrics stored as raw numbers.
- unit: "percent" for rates stored as decimals, "days" for durations in days (e.g. Days Until Renewal, base_range [25, 60]), "currency" for money, "number" for anything else (scores, counts, averages that aren't rates). Only "percent" metrics are formatted as percentages.
- pulse_agg: "AGGREGATION_AVERAGE" for rates, "AGGREGATION_SUM" for flows/counts.
"""

# Minimum data requirements per dashboard template
TEMPLATE_REQUIREMENTS = {
    "z_layout":         {"min_metrics": 6, "min_dimensions": 4, "description": "Z Layout needs 6 metrics and 4 dimensions for BAN tiles, filters, and breakdowns"},
    "f_layout":         {"min_metrics": 6, "min_dimensions": 4, "description": "F Layout needs 6 metrics and 4 dimensions"},
    "exec_summary":     {"min_metrics": 6, "min_dimensions": 4, "description": "Executive Summary needs 6 metrics and 4 dimensions"},
    "trend_breakdown":  {"min_metrics": 6, "min_dimensions": 4, "description": "Trend & Breakdown needs 6 metrics and 4 dimensions"},
    "standard":         {"min_metrics": 6, "min_dimensions": 4, "description": "Standard layout needs 6 metrics and 4 dimensions"},
}


def _find_existing_demo(company):
    """Look for a previously built demo matching this company name."""
    demos_dir = PROJECT_ROOT / "demos"
    if not demos_dir.exists():
        return None

    company_lower = company.lower().replace(" ", "_").replace("'", "")
    for d in demos_dir.iterdir():
        if not d.is_dir() or d.name.startswith("."):
            continue
        if company_lower in d.name.lower() or d.name.lower() in company_lower:
            csv_files = sorted(d.glob("*.csv"))
            if csv_files:
                try:
                    df = _pd().read_csv(str(csv_files[-1]), nrows=3)
                    cp_file = d / f"{d.name}_checkpoint.json"
                    cp = {}
                    if cp_file.exists():
                        cp = json.loads(cp_file.read_text())
                    return {
                        "slug": d.name,
                        "columns": list(df.columns),
                        "sample_row": df.iloc[0].to_dict() if len(df) > 0 else {},
                        "build_type": cp.get("build_type", "unknown"),
                        "company": cp.get("company", d.name),
                    }
                except Exception:
                    pass
    return None


JSON_FIX_SYSTEM = "You fix JSON syntax without changing content."


def _parse_story_json(text, ask_fix):
    """The story JSON from Claude's reply. A syntax slip (an unescaped quote, a missing comma) is sent back once with
    the error for a corrected copy, as revintel.llm.ask_json does: one slip used to fail the Story step outright
    ("AI returned malformed JSON: Expecting ',' delimiter: line 121", 2026-12-07)."""
    def parse(t):
        try:
            return json.loads(t), None
        except json.JSONDecodeError as e:
            match = re.search(r'\{[\s\S]*\}', t)
            if not match:
                return None, e
            try:
                return json.loads(match.group()), None
            except json.JSONDecodeError as e2:
                return None, e2
    result, err = parse(text)
    if result is not None:
        return result
    body = (re.search(r'\{[\s\S]*\}', text) or re.search(r'[\s\S]*', text)).group()
    snippet = body[max(0, err.pos - 300): err.pos + 300]
    fixed = ask_fix(f"This JSON failed to parse: {err.msg} at line {err.lineno} column {err.colno}.\n"
                    f"Context around the error:\n{snippet}\n\nReturn the complete corrected JSON object, same content, "
                    f"inside a ```json fence and nothing else.\n\n```json\n{body}\n```")
    fixed = re.sub(r'```\s*', '', re.sub(r'```json\s*', '', fixed)).strip()
    result, err2 = parse(fixed)
    if result is None:
        raise RuntimeError(f"AI returned malformed JSON twice ({err2.msg} at line {err2.lineno}). Go Back and click Next: Generate Story again.")
    return result


def _claude_text(cfg, system, user_msg, max_tokens=4096):
    """One Claude call over whichever credentials AIO has (gateway, OAuth token or API key). Returns the text."""
    from claude_model import pick, gateway_id
    model = pick("story")
    if cfg["mode"] == "bedrock_gateway":
        import aio_http as req
        url = f"{cfg['base_url']}/model/{gateway_id(model)}/invoke"
        from claude_credentials import gateway_headers
        headers = gateway_headers(cfg)
        body = {
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user_msg}],
        }
        r = req.post(url, headers=headers, json=body,
                     verify=cfg.get("ca_bundle", True), timeout=90)
        r.raise_for_status()
        text = ""
        for block in r.json().get("content", []):
            if block.get("type") == "text":
                text += block["text"]
    elif cfg.get("api_key", "").startswith("sk-ant-oat"):
        import aio_http as req
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "Authorization": f"Bearer {cfg['api_key']}",
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user_msg}],
        }
        r = req.post(url, headers=headers, json=body, timeout=90)
        r.raise_for_status()
        text = ""
        for block in r.json().get("content", []):
            if block.get("type") == "text":
                text += block["text"]
    else:
        import anthropic
        client = anthropic.Anthropic(api_key=cfg["api_key"])
        resp = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user_msg}],
        )
        text = resp.content[0].text
    return text


# ---------------------------------------------------------------------------
# Signal plan check — the plan must name things the story itself contains
# ---------------------------------------------------------------------------

def _same(a, b):
    """Case- and spacing-insensitive match (for 'west ' vs 'West')."""
    return re.sub(r"\s+", " ", str(a)).strip().lower() == re.sub(r"\s+", " ", str(b)).strip().lower()


def _primary_label(story):
    mcs = story.get("metric_config") or []
    primary = [m for m in mcs if m.get("is_primary")]
    return (primary[0] if primary else mcs[0]).get("label", "") if mcs else ""


def normalize_signal_plan(story):
    """Rewrite plan names that differ from the story's only by case or spacing (in place)."""
    plan = story.get("signal_plan")
    if not isinstance(plan, dict):
        return story
    dims, dv = story.get("dimensions") or [], story.get("dimension_values") or {}
    for key in ("culprit", "culprit_detail"):
        part = plan.get(key)
        if not isinstance(part, dict):
            continue
        dim = next((d for d in dims if _same(d, part.get("dimension", ""))), None)
        if dim:
            part["dimension"] = dim
            val = next((v for v in dv.get(dim, []) if _same(v, part.get("value", ""))), None)
            if val is not None:
                part["value"] = val
    label = next((m.get("label") for m in story.get("metric_config") or []
                  if _same(m.get("label", ""), plan.get("counter_trend_metric", ""))), None)
    if label:
        plan["counter_trend_metric"] = label
    return story


def signal_plan_problems(story):
    """What in the story's signal_plan the data generator couldn't honour. [] means the plan is usable.

    The verifier only finds these after the data is built, and can't fix them by redrawing
    (a culprit value that isn't one of the dimension's values never appears in the data).
    A dimension with no dimension_values listed can't be checked and is skipped.
    """
    plan = story.get("signal_plan")
    if not isinstance(plan, dict) or not plan:
        return ["signal_plan is missing"]
    dims, dv = story.get("dimensions") or [], story.get("dimension_values") or {}
    labels = [m.get("label", "") for m in story.get("metric_config") or []]
    problems = []

    def check(key, required):
        part = plan.get(key)
        if not isinstance(part, dict) or not part.get("dimension"):
            if required:
                problems.append(f'{key} is missing')
            return None
        dim, val = part.get("dimension"), part.get("value")
        if dim not in dims:
            problems.append(f'{key}.dimension "{dim}" is not one of the dimensions ({", ".join(dims)})')
            return None
        if dv.get(dim) and val not in dv[dim]:
            problems.append(f'{key}.value "{val}" is not a value of {dim} ({", ".join(map(str, dv[dim]))})')
        return dim

    culprit_dim = check("culprit", required=True)
    detail_dim = check("culprit_detail", required=False)
    if culprit_dim and detail_dim and culprit_dim == detail_dim:
        problems.append(f'culprit_detail must use a different dimension than culprit ("{culprit_dim}")')
    counter = plan.get("counter_trend_metric")
    if counter:
        if counter not in labels:
            problems.append(f'counter_trend_metric "{counter}" is not a metric label ({", ".join(labels)})')
        elif counter == _primary_label(story):
            problems.append(f'counter_trend_metric "{counter}" is the primary metric; it must be a different metric')
    return problems


PLAN_FIX_SYSTEM = ("You correct one JSON object so it is consistent with the lists you are given. "
                   "Reply with JSON only, no prose and no code fences.")


def _plan_fix_prompt(story, problems):
    labels = [m.get("label", "") for m in story.get("metric_config") or []]
    return f"""A demo story's signal_plan names things that are not in the story's own data.

Problems:
{chr(10).join("- " + p for p in problems)}

Dimensions and their only allowed values:
{json.dumps({d: (story.get("dimension_values") or {}).get(d, []) for d in story.get("dimensions") or []}, indent=1)}

Metric labels (exact): {json.dumps(labels)}
Primary metric: {json.dumps(_primary_label(story))}

Story summary: {story.get("story_summary", "")}
Signal description: {story.get("signal_description", "")}
Current signal_plan: {json.dumps(story.get("signal_plan") or {})}

Return this JSON:
{{"signal_plan": {{"culprit": {{"dimension": "...", "value": "..."}}, "culprit_detail": {{"dimension": "...", "value": "..."}}, "counter_trend_metric": "...", "onset_months_ago": 6}},
 "story_summary": "...", "signal_description": "..."}}

Rules:
- culprit.dimension and culprit_detail.dimension are two different dimensions from the list; each value is copied exactly from that dimension's allowed values. Pick the values closest to what the story describes (a story that says "West region (Oregon/Northern California)" with Region values Oregon, Northern California, Alaska means culprit value "Oregon").
- counter_trend_metric is copied exactly from the metric labels and is not the primary metric.
- Keep onset_months_ago as it is unless it is missing (then use 6).
- story_summary and signal_description: the same text, changed only where needed so they name the culprit and drill-down values you chose."""


def ensure_valid_signal_plan(story, ask):
    """Make the story's signal_plan usable, or raise a clear error. `ask(prompt) -> text` calls Claude.

    Order: fix case/spacing differences ourselves; if problems remain, ask Claude to correct
    the plan once; if it is still wrong, stop here rather than build data with a random culprit.
    """
    normalize_signal_plan(story)
    problems = signal_plan_problems(story)
    if not problems:
        return story
    try:
        text = re.sub(r"```(?:json)?", "", ask(_plan_fix_prompt(story, problems))).strip()
        match = re.search(r"\{[\s\S]*\}", text)
        fix = json.loads(match.group()) if match else {}
    except Exception:
        fix = {}
    if isinstance(fix.get("signal_plan"), dict):
        candidate = {**story, "signal_plan": fix["signal_plan"]}
        normalize_signal_plan(candidate)
        if not signal_plan_problems(candidate):
            story["signal_plan"] = candidate["signal_plan"]
            for key in ("story_summary", "signal_description"):
                if isinstance(fix.get(key), str) and fix[key].strip():
                    story[key] = fix[key].strip()
            return story
        problems = signal_plan_problems(candidate)
    raise RuntimeError("The generated story names a segment that isn't in its own data ("
                       + "; ".join(problems[:3]) + "). Click Generate again to get a new story.")


def generate_story(company, industry, use_case, audience, notes="", research_depth="quick", dashboard_template=None):
    """Call Claude API to generate story + metrics with web research. Returns dict."""
    from app import _get_chat_config

    cfg = _get_chat_config()
    if not cfg:
        raise RuntimeError("No API key configured for AI generation")

    # --- Web research (same 5 areas as CLI /build-demo) ---
    research_context = ""
    brand_colors = {}
    try:
        from researcher import research_company, format_research_for_prompt
        research = research_company(
            company=company,
            industry=industry,
            use_case=use_case,
            depth=research_depth,
        )
        research_context = format_research_for_prompt(research)
        brand_colors = research.get("brand_colors", {})
    except Exception:
        pass

    prior_context = ""
    existing = _find_existing_demo(company)
    if existing:
        cols = existing["columns"]
        metric_cols = [c for c in cols if c not in ("Record ID", "Date", "Day_Offset", "Entity ID", "Unit ID")]
        prior_context = f"""
IMPORTANT — A demo was previously built for this company. Here is the prior configuration:
- Demo slug: {existing['slug']}
- Previous build type: {existing['build_type']}
- Columns in the dataset: {', '.join(cols)}
- Metric/dimension columns: {', '.join(metric_cols)}
- Sample row: {json.dumps(existing['sample_row'], default=str)}

Reuse the same metrics, dimensions, and field names from the prior build. Match the column names exactly so the new build is consistent with the existing data. Adapt for the requested output platform if different."""

    depth_context = ""
    if research_depth == "detailed":
        depth_context = """
RESEARCH DEPTH: DETAILED
Go deep on this company's actual business model, industry dynamics, and real KPIs. Use real department names, real product lines, real geographic footprint where possible. The story should reference plausible industry benchmarks and use terminology the audience would recognize from their day-to-day work. Include dimension values that match the company's real operations (e.g. actual regions they operate in, actual product categories they sell)."""
    else:
        depth_context = """
RESEARCH DEPTH: QUICK
Generate a solid demo configuration using reasonable industry defaults. Dimension values MUST be specific and realistic for the company — use real department names, real product lines, real regions, real segments. NEVER use generic placeholders like "Category A", "Region 1", "Segment 1", "Department 1"."""

    # Generate enough metrics/dimensions to support any template
    template_context = ""
    if dashboard_template and dashboard_template in TEMPLATE_REQUIREMENTS:
        tpl_reqs = TEMPLATE_REQUIREMENTS[dashboard_template]
        template_context = f"""
DASHBOARD REQUIREMENTS: Generate at least {tpl_reqs['min_metrics']} metrics and at least {tpl_reqs['min_dimensions']} dimensions."""
    else:
        template_context = """
DASHBOARD REQUIREMENTS: Generate at least 4 metrics and at least 3 dimensions to support the widest range of dashboard templates."""

    user_msg = f"""Company: {company}
Industry: {industry}
Use case / topic: {use_case}
Audience: {audience}
Additional context: {notes or 'None'}
{template_context}
{depth_context}
{research_context}
{prior_context}"""

    text = _claude_text(cfg, STORY_SYSTEM_PROMPT, user_msg)

    # Strip markdown code fences if present
    text = re.sub(r'```json\s*', '', text)
    text = re.sub(r'```\s*', '', text)
    text = text.strip()

    result = _parse_story_json(text, lambda prompt: _claude_text(cfg, JSON_FIX_SYSTEM, prompt))

    # Validate dimension_values — reject generic placeholders like "College 1", "Region 3"
    dims = result.get("dimensions", [])
    dv = result.get("dimension_values", {})
    for dim in dims:
        vals = dv.get(dim, [])
        if not vals:
            continue
        dim_base = re.sub(r'[^a-z]', '', dim.lower())
        def _is_generic(v):
            if len(v) <= 2:
                return True
            v_base = re.sub(r'[\s_]*\d+$', '', v).strip()
            v_clean = re.sub(r'[^a-z]', '', v_base.lower())
            return v_clean == dim_base or v_clean.startswith(dim_base[:6]) and len(v_clean) <= len(dim_base) + 2
        generic_count = sum(1 for v in vals if _is_generic(v))
        if generic_count > len(vals) / 2:
            dv.pop(dim, None)
    result["dimension_values"] = dv

    # The plan must name a culprit, drill-down and counter-trend that exist in this story.
    # Otherwise the build can't honour it and the data's culprit is random (seen live: plan said
    # Region "West" when the values were Oregon / Northern California / ...)
    if result.get("metric_config"):
        ensure_valid_signal_plan(result, lambda prompt: _claude_text(cfg, PLAN_FIX_SYSTEM, prompt, max_tokens=1024))

    # Attach brand colors from research (if found and not already in result)
    if brand_colors and not result.get("brand_colors"):
        result["brand_colors"] = brand_colors

    return result


# ---------------------------------------------------------------------------
# Data generation
# ---------------------------------------------------------------------------

def signal_ramp(d, onset=-3, shape="accelerating", duration=3):
    if isinstance(d, _pd().Timestamp):
        d = d.date()
    months_from_today = (d.year - TODAY.year) * 12 + (d.month - TODAY.month)
    months_from_onset = months_from_today - onset
    if months_from_onset <= 0:
        return 0.0
    progress_val = min(1.0, months_from_onset / duration)
    if shape == "accelerating":
        return progress_val ** 2
    if shape == "step":
        return 1.0 if progress_val >= 0.3 else 0.0
    return progress_val


def apply_signal_plan(story_config):
    """Line the data up with the story's signal_plan (in place).

    Puts the culprit's dimension first and the drill-down dimension second
    (the generator signals on dimension 0 and compounds on dimension 1, and
    the dashboard slots follow this order), and sets signal_onset from
    onset_months_ago. Plans that name unknown dimensions are ignored.
    """
    plan = story_config.get("signal_plan") or {}
    dims = list(story_config.get("dimensions", []))
    order = [(plan.get(k) or {}).get("dimension") for k in ("culprit", "culprit_detail")]
    front = [d for d in order if d in dims]
    if front and len(set(front)) == len(front):
        story_config["dimensions"] = front + [d for d in dims if d not in front]
    months = plan.get("onset_months_ago")
    if isinstance(months, (int, float)) and 2 <= months <= 12:
        story_config["signal_onset"] = -int(months)
    story_config.setdefault("signal_onset", -3)
    return story_config


MAX_SIGNAL_DRAWS = 4


def _designed_effect(story_config, adv):
    """What the build's settings should give the culprit (signal_verifier
    expected_effect), with this generator's multipliers: a 1.8-2.5x culprit,
    a 1.45x drill-down cell scaled into the signal, and the 100% ceiling on rates."""
    from signal_verifier import expected_effect
    mcs = story_config["metric_config"]
    primary = next((m for m in mcs if m.get("is_primary")), mcs[0])
    up_good = primary.get("sentiment", "up_is_good") == "up_is_good"
    dims = story_config.get("dimensions", [])
    plan = story_config.get("signal_plan") or {}
    culprit_mult = worst = 2.15                     # mean of the culprit's uniform(1.8, 2.5)
    n2 = len((story_config.get("dimension_values") or {}).get(dims[1], [])) if len(dims) > 1 else 0
    if n2 > 1:
        has_detail = bool((plan.get("culprit_detail") or {}).get("value"))
        cells = [1.45] + [1.05] * (n2 - 1) if has_detail else [1.05] * n2
        culprit_mult *= sum(cells) / len(cells)
        worst *= 1.45 if has_detail else 1.0
    max_effect = None
    br = primary.get("base_range") or [0.55, 0.85]
    base = (br[0] + br[1]) / 2
    if not up_good and is_percent_metric(primary) and base > 0:
        max_effect = 1.0 / base - 1.0
    return expected_effect(
        adv.get("signal_magnitude", 0.40), abs(int(adv.get("signal_onset", -3))),
        shape=adv.get("signal_shape", "accelerating"), culprit_mult=culprit_mult,
        worst_mult=worst, up_is_good=up_good, max_effect=max_effect)


def generate_data(story_config, q=None, advanced=None):
    """Generate synthetic data from story config. Returns DataFrame.

    Each draw is checked against the story's signal_plan (signal_verifier): the
    named culprit must be the worst segment, visible above the noise, with the
    drill-down cell steeper and the counter-trend metric improving. A draw that
    misses is redrawn (up to MAX_SIGNAL_DRAWS); the best one is kept. A plan the
    data can't meet (a value that isn't in the data, a culprit off the signal
    dimension) isn't redrawn. Stories without a signal_plan are generated once.
    """
    from signal_verifier import verify_signal, format_report
    plan = story_config.get("signal_plan") or {}
    if not plan.get("culprit"):
        return _generate_data_once(story_config, q, advanced)

    adv = advanced or {}
    # Same fallback as _generate_data_once, so the check measures the onset the data has
    onset = abs(int(adv.get("signal_onset", -3)))
    expected = _designed_effect(story_config, adv)
    dims = story_config.get("dimensions", [])

    best = None
    for draw in range(1, MAX_SIGNAL_DRAWS + 1):
        df = _generate_data_once(story_config, q, advanced)
        report = verify_signal(df, story_config["metric_config"], dims, plan,
                               onset_months=onset, today=TODAY, expected=expected,
                               signal_dims=dims[:1])
        score = (len(report["failures"]), -(report["stats"].get("culprit_z") or 0))
        if best is None or score < best[0]:
            best = (score, df, report)
        if report["ok"]:
            break
        miss = "; ".join(c["message"] for c in report["failures"])
        if not report["fixable_by_redraw"]:
            if q:
                progress(q, "warn", f"The signal plan can't be met ({miss}) — not redrawing", -1)
            break
        if q:
            progress(q, "warn", f"Draw {draw}: the data missed the story ({miss}) — redrawing"
                     if draw < MAX_SIGNAL_DRAWS else f"Draw {draw}: still missed the story ({miss})", -1)
    _, df, report = best
    story_config["signal_check"] = {"ok": report["ok"], "draws": draw, "stats": report["stats"],
                                    "report": format_report(report)}
    if q:
        st = report["stats"]
        if report["ok"]:
            msg = (f"Signal check passed after {draw} draw(s): "
                   f"{st['culprit'][1]} {st['culprit_effect']:+.0%}")
        else:
            # A plan problem explains the rest, so it leads
            first = next((c for c in report["failures"] if not c["redraw"]), report["failures"][0])
            msg = f"Signal check FAILED after {draw} draw(s): {first['message']}"
        progress(q, "data" if report["ok"] else "warn", msg, -1)
    return df


def _generate_data_once(story_config, q=None, advanced=None):
    """One draw of the synthetic data (see generate_data)."""
    metric_config = story_config["metric_config"]
    # Normalize legacy "down_is_good" sentiment to "up_is_bad"
    for mc in metric_config:
        if mc.get("sentiment") == "down_is_good":
            mc["sentiment"] = "up_is_bad"
    dimensions = story_config.get("dimensions", ["Region", "Category", "Segment"])
    advanced = advanced or {}

    history_months = advanced.get("history_months", 24)
    signal_magnitude = advanced.get("signal_magnitude", 0.40)
    supporting_magnitude = advanced.get("supporting_magnitude", 0.12)
    signal_onset = advanced.get("signal_onset", -3)
    signal_shape = advanced.get("signal_shape", "accelerating")

    story_dim_values = story_config.get("dimension_values", {})
    # Build case-insensitive lookup for dimension values
    _sdv_lower = {k.lower().replace("_", " "): v for k, v in story_dim_values.items()}
    dim_values = {}
    for dim in dimensions:
        dim_key = dim.lower().replace("_", " ")
        matched = story_dim_values.get(dim) or _sdv_lower.get(dim_key)
        if matched:
            dim_values[dim] = matched
        elif dim_key in ("region", "location", "geography"):
            dim_values[dim] = ["Northeast", "Southeast", "Midwest", "Southwest", "West"]
        elif dim_key in ("category", "type", "product", "product category"):
            dim_values[dim] = ["Category A", "Category B", "Category C", "Category D"]
        elif dim_key in ("department", "team", "group"):
            dim_values[dim] = ["Sales", "Marketing", "Operations", "Support"]
        elif dim_key in ("segment", "tier", "level"):
            dim_values[dim] = ["Enterprise", "Mid-Market", "SMB", "Startup"]
        else:
            dk = dim_key
            if any(w in dk for w in ("class", "cohort", "year", "incoming")):
                dim_values[dim] = ["Fall 2022", "Fall 2023", "Fall 2024", "Spring 2025"]
            elif any(w in dk for w in ("college", "school", "faculty", "division")):
                dim_values[dim] = ["Engineering & Sciences", "Business", "Arts & Humanities", "Health Sciences"]
            elif any(w in dk for w in ("status", "population", "demographic", "student")):
                dim_values[dim] = ["First-Generation", "Continuing-Generation", "Transfer", "International"]
            elif any(w in dk for w in ("program", "plan", "service", "product")):
                dim_values[dim] = ["Core Program", "Premium Program", "Specialized Program", "Pilot Program"]
            elif any(w in dk for w in ("size", "band", "tier")):
                dim_values[dim] = ["Large", "Mid-Size", "Small", "Micro"]
            elif any(w in dk for w in ("channel", "source", "method")):
                dim_values[dim] = ["Direct", "Partner", "Digital", "Referral"]
            else:
                dim_values[dim] = [f"{dim} A", f"{dim} B", f"{dim} C", f"{dim} D"]
            if q:
                progress(q, "warn", f"No dimension values for '{dim}' — using inferred defaults", -1)

    # Per-dimension signal multipliers: culprit (1.5-2.5x), moderate (0.8-1.2x),
    # flat (0.0-0.3x), and one counter-trend (-0.10 to -0.15)
    segment_mults = {}
    for dim in dimensions:
        vals = dim_values[dim]
        mults = [random.uniform(1.8, 2.5)]   # culprit segment
        mults.append(random.uniform(0.8, 1.2))  # moderate
        mults.append(random.uniform(0.0, 0.3))  # flat
        mults.append(random.uniform(-0.15, -0.08))  # counter-trend
        while len(mults) < len(vals):
            mults.append(random.uniform(0.3, 1.0))
        random.shuffle(mults)
        segment_mults[dim] = dict(zip(vals, mults[:len(vals)]))

    # The story's named culprit gets the culprit multiplier (the shuffle above
    # otherwise picks one at random and the walkthrough names a different segment)
    plan = story_config.get("signal_plan") or {}
    culprit = plan.get("culprit") or {}
    if dimensions and culprit.get("value") in segment_mults[dimensions[0]]:
        sm = segment_mults[dimensions[0]]
        top = max(sm, key=sm.get)
        sm[top], sm[culprit["value"]] = sm[culprit["value"]], sm[top]
    detail_value = (plan.get("culprit_detail") or {}).get("value")

    # 2D compound multiplier table for the primary culprit dimension pair
    # Creates the "drill deeper" story: overall down → dim1 filtered → dim1+dim2 filtered → steeper
    compound_2d = {}
    if len(dimensions) >= 2:
        dim1_vals = dim_values[dimensions[0]]
        dim2_vals = dim_values[dimensions[1]]
        culprit_dim1 = max(segment_mults[dimensions[0]], key=segment_mults[dimensions[0]].get)
        for v1 in dim1_vals:
            for v2 in dim2_vals:
                if v1 == culprit_dim1:
                    # Centered on the culprit's own multiplier, so the culprit stays
                    # clearly worst on average (an independent 1.2-2.8 draw could
                    # average out level with the moderate segment)
                    compound_2d[(v1, v2)] = segment_mults[dimensions[0]][v1] * (
                        1.45 if v2 == detail_value else random.uniform(0.85, 1.25))
                else:
                    compound_2d[(v1, v2)] = segment_mults[dimensions[0]].get(v1, 0.5)

    # Noise scale by segment size (larger segments = smoother)
    noise_scales = {}
    for dim in dimensions:
        vals = dim_values[dim]
        sorted_vals = sorted(vals, key=lambda v: abs(segment_mults[dim].get(v, 0)), reverse=True)
        for i, v in enumerate(sorted_vals):
            noise_scales[(dim, v)] = 0.022 - (i * 0.004)

    grain = advanced.get("grain", "monthly")
    freq_map = {"daily": "D", "weekly": "W-MON", "monthly": "MS"}
    freq = freq_map.get(grain, "MS")

    start_date = TODAY - relativedelta(months=history_months)
    dates = _pd().date_range(start_date, TODAY, freq=freq).date.tolist()

    # Background variation (segment levels, seasonality, drift, shocks) so the
    # data doesn't look flat — the designed signal is applied on top of it
    from data_generator import Realism, cap_signal, signal_scale
    # Worst segment drops at most MAX_DECLINE (45%); every segment scales alike
    # Scale from the segment multipliers, not the 2D drill cells: one extreme
    # cell (up to 2.8x) would shrink the whole story into the noise. The few
    # deepest cells above the line are held by cap_signal.
    # The story's drill-down cell (culprit x detail, 1.45x) is included so the cap
    # doesn't flatten it back to the rest of the culprit segment.
    _scale_mults = list(segment_mults[dimensions[0]].values()) + [
        v for (v1, v2), v in compound_2d.items() if detail_value and v2 == detail_value and v1 == culprit_dim1]
    signal_magnitude *= signal_scale(signal_magnitude, _scale_mults)
    _plan = story_config.get("signal_plan") or {}
    _neutral = {((_plan.get(k) or {}).get("dimension"), (_plan.get(k) or {}).get("value"))
                for k in ("culprit", "culprit_detail") if _plan.get(k)}
    realism = Realism(metric_config, dimensions, dim_values, dates,
                      seed=random.randrange(1 << 30),
                      strength=float(advanced.get("variability", 1.0)),
                      neutral=_neutral)

    n_entities = 2
    from itertools import product as cartprod
    dim_combos = list(cartprod(*[dim_values[d] for d in dimensions]))

    rows = []
    entity_id = 0
    for combo in dim_combos:
        for ent in range(n_entities):
            entity_id += 1
            eid = f"E-{entity_id:04d}"
            base_values = {}
            for m in metric_config:
                br = m.get("base_range", [0.55, 0.85])
                base_values[m["field"]] = random.uniform(br[0], br[1])

            for dt in dates:
                ramp = signal_ramp(dt, onset=signal_onset, shape=signal_shape, duration=abs(signal_onset))

                # 2D compound multiplier if available, else fall back to dim1 scalar
                if compound_2d and len(dimensions) >= 2:
                    combined_mult = compound_2d.get((combo[0], combo[1]),
                                                     segment_mults[dimensions[0]].get(combo[0], 0.5))
                else:
                    combined_mult = segment_mults[dimensions[0]].get(combo[0], 0.5)

                # Noise based on first dimension's segment size
                ns = noise_scales.get((dimensions[0], combo[0]), 0.015)

                row = {"Record ID": f"{eid}_{dt.strftime('%Y%m%d')}", "Date": dt, "Entity ID": eid}
                for i, dim in enumerate(dimensions):
                    row[dim] = combo[i]

                row_dims = dict(zip(dimensions, combo))
                for mc in metric_config:
                    base = base_values[mc["field"]] * realism.factor(mc["field"], row_dims, dt)
                    is_primary = mc.get("is_primary", False)
                    sent = mc.get("sentiment", "up_is_good")

                    if is_primary:
                        mag = signal_magnitude
                        mult = combined_mult
                    else:
                        mag = supporting_magnitude
                        mult = combined_mult * 0.7

                    # Noise relative to the value (a fixed ±0.02 vanished on $185K deals)
                    noise = random.gauss(0, ns) * abs(base) + realism.row_noise(mc["field"], base)
                    # Signal direction: "up_is_good" metrics decline, others increase.
                    # Capped: a 2.5x culprit at 0.40 magnitude would otherwise drop 100%.
                    if mc["label"] == plan.get("counter_trend_metric"):
                        # The story's counter-trend metric improves (up to ~45% at full signal, most in
                        # the culprit) while the rest decline — the "working harder" mask
                        improve = 0.30 * ramp * min(1.5, 0.5 + abs(combined_mult) / 2)
                        val = base * (1 + improve if sent == "up_is_good" else 1 - improve) + noise
                    elif sent == "up_is_good":
                        val = base * (1 - cap_signal(mag * ramp * mult)) + noise
                    else:
                        val = base * (1 + cap_signal(mag * ramp * mult, worsens_upward=True)) + noise

                    if mc["agg"] == "Average":
                        br = mc.get("base_range", [0.55, 0.85])
                        floor = max(0.001, br[0] * 0.3)
                        # Only rates are capped at 100% — a days/score average isn't
                        ceiling = min(1.0, br[1] * 2.5) if is_percent_metric(mc) else br[1] * 2.5
                        val = max(floor, min(ceiling, val))
                    else:
                        # Legacy 0-1 base_range for a Sum metric meant "thousands"; real
                        # ranges (e.g. 32-48 activities) are used as-is
                        br = mc.get("base_range", [0.55, 0.85])
                        val = max(0, val * 1000 if br[1] <= 1.0 else val)

                    row[mc["label"]] = round(val, 4)

                    # Goal target column (constant)
                    goal = mc.get("goal")
                    if goal:
                        row[goal.get("field", f"{mc['label']} Target")] = goal["value"]

                day_offset = (dt - TODAY).days
                row["Day_Offset"] = day_offset
                rows.append(row)

    df = _pd().DataFrame(rows)
    if q:
        progress(q, "data", f"Generated {len(df)} rows, {len(df.columns)} columns", -1)
        if len(df) > LARGE_DATASET_ROWS:
            progress(q, "warn", f"⚠ {len(df):,} rows is large ({grain} grain × {len(dim_combos)} dimension "
                                "combinations × 2). Loading, Pulse indexing and Concierge get slow and can time out; "
                                "weekly or monthly grain (or fewer dimension values) is safer.", -1)
    return df


# ---------------------------------------------------------------------------
# Walkthrough document generation
# ---------------------------------------------------------------------------

def concierge_prompts(metric_config, story_config):
    """The story's Concierge question sequence: [(title, question), ...]."""
    lead_label = metric_config[0]["label"] if metric_config else "the primary metric"
    lead = lead_label.lower()
    dims = story_config.get("dimensions", [])
    supporting = metric_config[1:4]
    n = trend_window_months(story_config)
    window = f"over the last {n} months"
    worsening = "increase" if metric_config and metric_config[0].get("sentiment") in ("up_is_bad", "down_is_good") else "decline"

    # Each question names the window: without it Concierge picks its own
    # (often 6-vs-6 or 12 months) and a recent decline reads as "stable"
    prompts = [("Opening", f"How has {lead} changed {window}?")]
    if dims:
        prompts.append((f"Drill — {dims[0]}", f"Which {dims[0].lower()} has had the biggest {worsening} in {lead} {window}?"))
    if len(dims) >= 2:
        prompts.append((f"Drill — {dims[1]}", f"Within that {dims[0].lower()}, how has {lead} changed by {dims[1].lower()}?"))
    if supporting:
        prompts.append((f"Root Cause — {supporting[0]['label']}", f"How has {supporting[0]['label'].lower()} changed {window} in that {dims[0].lower() if dims else 'segment'}?"))
    counter_metric = (story_config.get("signal_plan") or {}).get("counter_trend_metric")
    if counter_metric:
        # The story's counter-trend metric improves while the rest decline
        prompts.append(("Counter-Trend", f"How has {counter_metric.lower()} changed {window}?"))
    elif dims:
        # Otherwise the data's counter-trend is a segment of dimension 0 that improves
        prompts.append(("Counter-Trend", f"Is any {dims[0].lower()} improving on {lead} {window}?"))
    prompts.append(("At Risk", f"Where is {lead} most at risk, by {dims[1].lower() if len(dims) > 1 else 'segment'}?"))
    return prompts


def _concierge_answer(result):
    """Pull the answer text out of an analyze_data result.

    Salesforce errors come back as isError + a JSON list of {errorCode, message}
    (e.g. a 404 from /v1/analyze-semantic-data when Concierge isn't on for the
    org). Raise those with their message instead of failing on the list shape.
    """
    import html as _html_mod
    content = result if isinstance(result, list) else result.get("content", []) if isinstance(result, dict) else []
    text = content[0].get("text", "") if content else ""
    try:
        data = json.loads(text) if text else {}
    except json.JSONDecodeError:
        data = {"answer": text}
    if (isinstance(result, dict) and result.get("isError")) or isinstance(data, list):
        errs = data if isinstance(data, list) else [data]
        msg = "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errs)
        raise RuntimeError(msg or text or "Concierge returned an error")
    return _html_mod.unescape(data.get("answer", "(no response)"))


def concierge_captured(cp):
    """True when at least one live Concierge answer is saved."""
    return any(r.get("ok", not r.get("answer", "").startswith("(Concierge unavailable"))
               for r in cp.get("concierge_results", []))


def capture_concierge(cp, config, metric_config, story_config, q=None):
    """Ask the story's questions to Concierge and save the answers to cp["concierge_results"].

    Stops after the first failure: the questions build on each other, and an
    org without Concierge fails every one the same way.
    """
    from mcp_client import MCPClient
    mcp = MCPClient(config)
    if not mcp.available:
        raise RuntimeError("Tableau Next MCP isn't configured for this connection")
    mcp.authenticate()
    mcp.initialize()

    dims = story_config.get("dimensions", [])
    dim0_values = story_config.get("dimension_values", {}).get(dims[0], []) if dims else []
    worst = None  # the dimension-0 value the drill-down answer names

    results = []
    context = ""
    for title, ask in concierge_prompts(metric_config, story_config):
        # Concierge doesn't resolve "that region" from the previous answer — it asks
        # back which one. Name the value the drill-down found instead.
        if worst:
            ask = ask.replace(f"that {dims[0].lower()}", f"the {worst} {dims[0].lower()}")
        args = {"utterance": ask, "targetEntityType": "sdm",
                "targetEntityIdOrApiName": cp["sdm_api"]}
        if context:
            args["conversationContext"] = context
        try:
            answer = _concierge_answer(mcp.call_tool("analyze_data", args))
        except Exception as e:
            err = str(e)
            if "analyze-semantic-data" in err and "404" in err:
                err = ("Concierge isn't available on this org yet (Salesforce's analysis "
                       "service returned 404). Turn on Tableau Next / Concierge, then retry.")
            results.append({"title": title, "question": ask, "ok": False,
                            "answer": f"(Concierge unavailable: {err[:300]})"})
            progress(q, "warn", f"  {title}: failed — {err[:200]}", -1)
            break
        if dims and title == f"Drill — {dims[0]}" and not worst:
            # First value named in the answer (Concierge bolds it: **Midwest**)
            hits = sorted((answer.find(v), v) for v in dim0_values if v in answer)
            worst = hits[0][1] if hits else None
        context = f"Previous Q: {ask}\nPrevious A: {answer[:500]}"
        results.append({"title": title, "question": ask, "answer": answer, "ok": True})
        progress(q, "info", f"  {title}: captured", -1)

    # Flag impossible percentages (e.g. "3000%") — a sign a metric is
    # formatted as a percent but isn't one. Don't let it reach the walkthrough unseen.
    for r in results:
        if not r["ok"]:
            continue
        bad = [m for m in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s?%", r["answer"])
               if float(m.replace(",", "")) > 100]
        if bad:
            r["suspect"] = f"percent over 100% ({', '.join(bad[:3])}%)"
            progress(q, "warn", f"  {r['title']}: answer has {r['suspect']} — check the metric's Format", -1)

    cp["concierge_results"] = results
    captured = sum(r["ok"] for r in results)
    progress(q, "info", f"  Captured {captured} of {len(concierge_prompts(metric_config, story_config))} Concierge responses", -1)
    return results


def _answer_html(answer):
    """Concierge answer text → safe HTML. Answers can arrive double-encoded
    (`&#36;` for $) and use markdown bold (`**30%**`)."""
    import html as _html
    prev = None
    while prev != answer:  # decode until stable
        prev, answer = answer, _html.unescape(answer)
    out = _html.escape(answer.strip())
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    out = re.sub(r"(?m)^#{1,6}\s*(.+)$", r"<b>\1</b>", out)   # markdown headings
    out = re.sub(r"(?m)^\s*[-*]\s+", "&bull; ", out)            # bullets
    return out.replace("\n", "<br>")


def shot_html(path, alt, caption=""):
    """A walkthrough picture (walkthrough_shots.py / data apps), inline so the file stays self-contained."""
    import base64
    import html as _html
    if not path or not os.path.exists(path):
        return ""
    mime = "image/png" if path.endswith(".png") else "image/jpeg"
    data = base64.b64encode(open(path, "rb").read()).decode()
    cap = f"<figcaption class='subtitle'>{_html.escape(caption)}</figcaption>" if caption else ""
    return (f"<figure style='margin:10px 0 18px'><img src='data:{mime};base64,{data}' alt='{_html.escape(alt, quote=True)}' "
            f"style='width:100%;border:1px solid #d0d7de;border-radius:6px'>{cap}</figure>")


def _shot(checkpoint, key, alt, caption=""):
    return shot_html((checkpoint.get("walkthrough_shots") or {}).get(key), alt, caption)


def data_apps_section_html(slug, demo_dir):
    """"Data Apps" section: each data app built on this demo, with its picture and link."""
    import html as _html
    e = _html.escape
    apps = []
    for platform, name in (("next", "Tableau Next"), ("cloud", "Tableau Cloud")):
        p = os.path.join(demo_dir, f"{slug}_data_app_{platform}.json")
        try:
            dcp = json.load(open(p)) if os.path.exists(p) else {}
        except (OSError, json.JSONDecodeError):
            dcp = {}
        if dcp.get("url"):
            apps.append((name, dcp))
    if not apps:
        return []
    h = ["<h1>Data Apps</h1>",
         "<p class='subtitle'>Data apps built on this demo's data. Open them from the link; the picture shows the page as published.</p>"]
    for name, dcp in apps:
        a = dcp.get("app") or {}
        h.append(f"<h2>{e(name)}: {e(dcp.get('label') or dcp.get('title') or 'Data app')}</h2>")
        h.append(f"<p><a href='{e(dcp['url'], quote=True)}'>Open the data app</a> · published {e(dcp.get('published', ''))}</p>")
        if a.get("summary"):
            h.append(f"<p>{e(a['summary'])}</p>")
        if a.get("findings"):
            h.append("<ul>" + "".join(f"<li>{e(f)}</li>" for f in a["findings"]) + "</ul>")
        h.append(shot_html(dcp.get("image"), f"{name} data app"))
    return h


def concierge_section_html(checkpoint, metric_config, story_config):
    """Walkthrough "Concierge Prompts" section as a list of HTML strings.

    Only real answers are shown — a failed capture lists the question as
    "not captured". Used by generate_walkthrough() and by recapture_concierge(),
    which swaps just this section into an existing walkthrough.
    """
    import html as _html
    e = _html.escape
    h = []
    # Only real answers — a failed capture shows the question as "not captured"
    answered = {cr["title"]: cr for cr in checkpoint.get("concierge_results", [])
                if cr.get("ok", not cr.get("answer", "").startswith("(Concierge unavailable"))}
    h.append(f"<h1>Tableau Next — Concierge Prompts</h1>")
    h.append(_shot(checkpoint, "next_dashboard", "The Tableau Next dashboard",
                   "The dashboard in the workspace, as built. Ask Concierge the questions below from here."))
    if answered:
        h.append("<p class='subtitle'>Each question was asked to Concierge at build time. Responses are live AI-generated answers based on the actual demo data.</p>")
    else:
        h.append("<p class='subtitle'><b>Note:</b> Concierge wasn't available during this build. The prompts below are the questions to ask — run them live in the Tableau Next workspace, or use Retry Concierge on the My Demos page to capture the answers.</p>")
    prompts = concierge_prompts(metric_config, story_config)
    h.append(walkthrough_tips.arc_html(len(prompts)))
    for title, ask in prompts:
        cr = answered.get(title)
        h.append(f'<div class="step"><h2>{e(title)}</h2>')
        # Show the question as actually asked (it names the drill-down's segment)
        h.append(f'<p><b>Ask:</b> &ldquo;{e(cr["question"] if cr else ask)}&rdquo;</p>')
        if cr:
            h.append(f'<p><b>Expected response:</b> {_answer_html(cr["answer"])}</p>')
            if cr.get("suspect"):
                h.append(f'<p><b>Check before presenting:</b> this answer has a {e(cr["suspect"])}. Re-ask it live in Concierge.</p>')
        else:
            h.append('<p><b>Expected response:</b> <i>(not captured — run live in Concierge)</i></p>')
        h.append(walkthrough_tips.extras_html(title, "next"))
        h.append('</div>')
    return h


def recapture_concierge(slug, demo_dir, q=None):
    """Re-ask a built demo's Concierge questions and update its walkthrough.

    For builds where Concierge wasn't available at build time (e.g. Tableau Next
    wasn't enabled yet). Replaces only the Concierge section of the existing
    walkthrough HTML, so the rest (company overview, metrics, preferences) stays.
    Returns {"captured": n, "total": n, "error": str|None}.
    """
    from connections import load_config
    cp_path = os.path.join(demo_dir, f"{slug}_checkpoint.json")
    with open(cp_path) as f:
        cp = json.load(f)
    if not cp.get("sdm_api"):
        return {"captured": 0, "total": 0, "error": "This demo has no Tableau Next semantic model"}
    story_config = cp.get("story_config") or cp.get("story", {})  # full story when saved
    metric_config = story_config.get("metric_config", [])
    config = load_config(cp.get("_profile_key"), connection_type="salesforce")

    total = len(concierge_prompts(metric_config, story_config))
    try:
        results = capture_concierge(cp, config, metric_config, story_config, q)
    except Exception as e:
        return {"captured": 0, "total": total, "error": str(e)[:300]}
    _save_cp(cp, slug, demo_dir)

    wt_path = os.path.join(demo_dir, f"{slug}_demo_walkthrough.html")
    if os.path.exists(wt_path):
        with open(wt_path) as f:
            page = f.read()
        start = page.find("<h1>Tableau Next — Concierge Prompts</h1>")
        if start != -1:
            end = page.find("<h1>", start + 1)
            end = end if end != -1 else page.find("</body>", start)
            page = page[:start] + "\n".join(concierge_section_html(cp, metric_config, story_config)) + "\n" + page[end:]
            with open(wt_path, "w") as f:
                f.write(page)

    captured = sum(1 for r in results if r.get("ok"))
    failed = next((r["answer"] for r in results if not r.get("ok")), None)
    return {"captured": captured, "total": total, "error": failed if not captured else None}


LARGE_DATASET_ROWS = 100_000   # above this, loads/indexing/Concierge get slow (a 350k-row build timed out)
PULSE_INSIGHT_WAIT = 5 * 60   # new metrics answer "not enough data" (or nothing) for a few minutes
PULSE_INSIGHT_POLL = 20
PULSE_USELESS = ("don't have enough data", "not enough data", "rephrase your question",
                 "try the suggested questions", "unable to answer", "cannot determine")


def capture_pulse_insights(server, cp, metric_config, company, q=None, wait_seconds=PULSE_INSIGHT_WAIT):
    """Ask Pulse's AI (Brief API) the walkthrough's questions; saves cp["pulse_discover_results"].

    Pulse needs a few minutes after a metric is created before it answers, so first wait (up to
    wait_seconds) until the first metric gives a real answer. Returns the results list."""
    import time
    import aio_http as req
    server_url, auth_token = server.server_address, server.auth_token
    h_std = {"x-tableau-auth": auth_token, "Accept": "application/json"}
    h_brief = {"x-tableau-auth": auth_token,
               "Content-Type": "application/vnd.tableau.pulse.embeddingsservice.v1.GenerateInsightBriefRequest+json"}
    pairs = list(zip(cp.get("pulse_def_ids", []), cp.get("pulse_metric_ids", [])))

    def is_useless(answer):
        return any(p in answer.lower() for p in PULSE_USELESS)

    def clean(markup):
        c = re.sub(r'<span[^>]*>(.*?)</span>', r'\1', markup)
        c = re.sub(r'\[\[\d+\]\]\([^)]+\)', '', c)
        return re.sub(r'\*\*', '', c).strip()

    def context(i):
        def_id, metric_id = pairs[i]
        mc = metric_config[i] if i < len(metric_config) else metric_config[0]
        r_def = req.get(f"{server_url}/api/-/pulse/definitions/{def_id}", headers=h_std)
        r_met = req.get(f"{server_url}/api/-/pulse/definitions/{def_id}/metrics", headers=h_std)
        if not (r_def.ok and r_met.ok):
            return mc, None
        d = r_def.json()
        d = d.get("definition", d)
        m = (r_met.json().get("metrics") or [{}])[0]
        return mc, {"metadata": {"definition_id": def_id, "metric_id": metric_id,
                                 "name": f"{company} — {mc['label']}", "tags": []},
                    "metric": {"definition": d.get("specification", {}),
                               "extension_options": d.get("extension_options", {}),
                               "metric_specification": m.get("specification", {}),
                               "representation_options": d.get("representation_options", {})}}

    def ask(question, ctx):
        r = req.post(f"{server_url}/api/-/pulse/insights/brief", headers=h_brief, timeout=60, json={
            "language": "LANGUAGE_EN_US", "locale": "LOCALE_EN_US", "now": date.today().isoformat(),
            "messages": [{"content": question, "action_type": "ACTION_TYPE_SUMMARIZE", "role": "ROLE_USER",
                          "metric_group_context": [ctx], "metric_group_context_resolved": False}]})
        if r.status_code == 201:
            text = clean(r.json().get("markup", ""))
            return text if text and not is_useless(text) else None
        return None

    def variants(label):
        return [f"Summarize the overall trend for {label}", f"How has {label} changed over the past 6 months?",
                f"What does the data show for {label}?"]

    if not pairs:
        return []
    mc0, ctx0 = context(0)
    first = None
    deadline = time.time() + wait_seconds
    while ctx0:
        first = ask(variants(mc0["label"])[0], ctx0)
        if first or time.time() >= deadline:
            break
        progress(q, "insights", "Pulse is still processing the new metrics… waiting", -1)
        time.sleep(PULSE_INSIGHT_POLL)
        mc0, ctx0 = context(0)

    results = []
    for i in range(len(pairs)):
        try:
            mc, ctx = (mc0, ctx0) if i == 0 else context(i)
            if not ctx:
                continue
            answer, used = (first, variants(mc["label"])[0]) if i == 0 and first else (None, None)
            for v in ([] if answer else variants(mc["label"])):
                answer = ask(v, ctx)
                if answer:
                    used = v
                    break
            if answer:
                results.append({"question": used, "answer": answer, "metric": mc["label"]})
                progress(q, "insights", f"Q{i+1}: {mc['label']} — got response", -1)
            else:
                progress(q, "info", f"Q{i+1}: {mc['label']} — Pulse gave no answer; use Retry Pulse insights on My Demos later", -1)
        except Exception as e:
            progress(q, "info", f"Insight {i+1} failed: {str(e)[:100]}", -1)

    primary = [mc for mc in metric_config if mc.get("is_primary")]
    if primary:
        idx = next((j for j, m in enumerate(metric_config) if m["label"] == primary[0]["label"]), 0)
        if idx < len(pairs):
            mc, ctx = context(idx)
            for question in (f"What is driving the change in {mc['label']}?",
                             f"Which segments are most affected by the {mc['label']} decline?"):
                try:
                    answer = ask(question, ctx) if ctx else None
                    if answer:
                        results.append({"question": question, "answer": answer, "metric": mc["label"]})
                        progress(q, "insights", f"Story Q: {mc['label']} — got response", -1)
                except Exception:
                    pass

    if results:
        cp["pulse_discover_results"] = results
        progress(q, "insights", f"Captured {len(results)} Pulse AI insights", -1)
    return results


def recapture_pulse(slug, demo_dir, q=None):
    """Ask a built demo's Pulse questions again and rewrite its walkthrough. Returns {captured, total, error}."""
    from connections import load_config, get_tableau_token
    cp_path = os.path.join(demo_dir, f"{slug}_checkpoint.json")
    with open(cp_path) as f:
        cp = json.load(f)
    if not cp.get("pulse_def_ids"):
        return {"captured": 0, "total": 0, "error": "This demo has no Pulse metrics"}
    story_config = cp.get("story_config") or cp.get("story", {})
    metric_config = story_config.get("metric_config", [])
    total = len(cp["pulse_def_ids"])
    config = load_config(cp.get("_pulse_profile_key") or cp.get("_profile_key"), connection_type="tableau_cloud")
    server, _, _ = get_tableau_token(config)
    try:
        results = capture_pulse_insights(server, cp, metric_config, cp.get("company", slug), q, wait_seconds=0)
    except Exception as e:
        return {"captured": 0, "total": total, "error": str(e)[:300]}
    finally:
        server.auth.sign_out()
    if not results:
        return {"captured": 0, "total": total, "error": "Pulse gave no answers yet. Wait a few minutes and try again."}
    _save_cp(cp, slug, demo_dir)
    types = ("pulse", "next", "crma")
    built = [t for t in types if (t == "pulse" and cp.get("pulse_done")) or (t == "next" and cp.get("sdm_done"))
             or (t == "crma" and cp.get("crma_dataset_id"))]
    generate_walkthrough(slug, cp.get("company", slug), story_config, metric_config, built[-1] if built else "pulse",
                         cp, demo_dir)
    return {"captured": len(results), "total": total, "error": None}


def take_walkthrough_pictures(slug, demo_dir, cp, q=None):
    """Picture the demo's dashboards/workbook for the walkthrough (walkthrough_shots.py), then rewrite it.
    Never fails the build: a picture that can't be taken is logged and left out."""
    try:
        progress(q, "pictures", "Taking pictures of the dashboards for the walkthrough...", 98)
        _save_cp(cp, slug, demo_dir)   # capture() reads and updates the checkpoint on disk
        import walkthrough_shots
        shots = walkthrough_shots.capture(slug, log=lambda m: progress(q, "pictures", m, 98))
        with open(os.path.join(demo_dir, f"{slug}_checkpoint.json")) as f:
            cp.update(json.load(f))
        regenerate_walkthrough(slug, demo_dir)
        progress(q, "pictures", f"{len(shots)} picture(s) added to the walkthrough", 99)
        return shots
    except Exception as e:
        progress(q, "warn", f"⚠ No pictures for the walkthrough: {str(e)[:300]}", -1)
        return {}


def data_app_targets(cp, data_app):
    """(platform, profile, source, dest) for each data app ticked on the Build page that this build can host:
    Next on the demo's semantic model + workspace, Cloud on its Pulse datasource + project."""
    out = []
    for platform in (data_app or {}).get("platforms") or []:
        if platform == "next" and cp.get("sdm_api") and cp.get("ws_api"):
            out.append(("next", cp.get("_next_profile_key") or cp.get("_profile_key"), cp["sdm_api"], cp["ws_api"]))
        elif platform == "cloud" and cp.get("pulse_datasource_id") and cp.get("pulse_project_id"):
            out.append(("cloud", cp.get("_pulse_profile_key") or cp.get("_profile_key"), cp["pulse_datasource_id"],
                        cp["pulse_project_id"]))
    return out


def data_app_build(slug, demo_dir, cp, build_config, q):
    """The data apps the SE ticked, built on this demo's own data with its story (the dataapps engine, the same
    command the Data Apps page runs). Never fails the build: a failure says where to build the app instead."""
    import subprocess
    data_app = (build_config or {}).get("data_app") or {}
    wanted = [p for p in data_app.get("platforms") or [] if p in ("next", "cloud")]
    targets = data_app_targets(cp, data_app)
    cp.pop("data_app_warning", None)
    for p in wanted:
        if p not in [t[0] for t in targets]:
            what = "Tableau Next" if p == "next" else "Pulse"
            progress(q, "warn", f"⚠ No {what} data app: this build has no {what} output to build it on", -1)
    for platform, profile, source, dest in targets:
        name = "Tableau Next" if platform == "next" else "Tableau Cloud"
        if cp.get(f"data_app_{platform}_done"):
            progress(q, "data_app", f"{name} data app already built — skipping", 97)
            continue
        progress(q, "data_app", f"Building the {name} data app (Claude designs it from the story: 5-25 min)...", 97)
        cmd = [sys.executable, "-u", "-m", "dataapps", platform, "build", "--profile", profile, "--source", source,
               "--dest", dest, "--slug", slug]
        if data_app.get("ask"):
            cmd += ["--ask", data_app["ask"][:6000]]
        if data_app.get("brand"):
            cmd += ["--brand", data_app.get("website") or ""]
        env = dict(os.environ, AIO_NO_BROWSER_REAUTH="1")   # no hidden browser logins from a build
        last = ""
        try:
            with open(os.path.join(demo_dir, f"data_app_{platform}_build.log"), "a") as log:
                p = subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, bufsize=1, env=env)
                for line in p.stdout:
                    log.write(line); log.flush()
                    line = line.rstrip()
                    if line.strip() and not line.startswith("RESULT "):
                        last = line.strip()
                        progress(q, "data_app", f"  {line.strip()[:300]}", 97)
                p.wait()
        except Exception as e:
            p, last = None, str(e)
        if p is not None and p.returncode == 0:
            cp[f"data_app_{platform}_done"] = True
            _save_cp(cp, slug, demo_dir)
            progress(q, "data_app", f"{name} data app published", 97)
        else:
            cp["data_app_warning"] = f"The {name} data app wasn't built ({last[:200]}). Build it from Data Apps."
            _save_cp(cp, slug, demo_dir)
            progress(q, "warn", f"⚠ {cp['data_app_warning']}", -1)


def regenerate_walkthrough(slug, demo_dir=None):
    """Rewrite a built demo's walkthrough from its checkpoint (after new pictures, answers, data apps)."""
    demo_dir = demo_dir or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "demos", slug)
    with open(os.path.join(demo_dir, f"{slug}_checkpoint.json")) as f:
        cp = json.load(f)
    story_config = cp.get("story_config") or cp.get("story", {})
    metric_config = story_config.get("metric_config", [])
    built = [t for t in ("pulse", "next", "crma") if (t == "pulse" and cp.get("pulse_done")) or
             (t == "next" and cp.get("sdm_done")) or (t == "crma" and cp.get("crma_dataset_id"))]
    return generate_walkthrough(slug, cp.get("company", slug), story_config, metric_config,
                                built[-1] if built else "pulse", cp, demo_dir)


def _template_failed(cp, template_name, errors, q):
    """A picked template couldn't be deployed: say so plainly (build log, final message, walkthrough).
    The build still finishes with the standard dashboard so the demo isn't empty."""
    from template_deployer import AVAILABLE_TEMPLATES
    label = AVAILABLE_TEMPLATES.get(template_name, {}).get("label", template_name)
    cp["template_warning"] = (f"The {label} template couldn't be deployed, so this demo has a standard dashboard "
                              f"instead. Reason: {str(errors[0])[:300]}")
    progress(q, "warn", "⚠ " + cp["template_warning"], -1)


def workbook_bp_section_html(slug, company, story_config, metric_config, checkpoint, demo_dir):
    """Walkthrough section: the workbook's Tableau Agent business preferences and where to upload them. Writes the
    .md file first if the build didn't (demos built before it existed)."""
    from html import escape as e
    name = checkpoint.get("pulse_wb_business_preferences") or f"{slug}_workbook_business_preferences.md"
    path = os.path.join(demo_dir, name)
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(workbook_business_preferences(company, story_config, metric_config,
                                                  story_config.get("dimension_values", {})))
        checkpoint["pulse_wb_business_preferences"] = name
    with open(path) as f:
        text = f.read()
    wb = checkpoint.get("pulse_wb_name") or f"{company} — Dashboard"
    where = (f"In Tableau Cloud, open the workbook <b>{e(wb)}</b>, click <b>Edit</b>, open the dashboard and the "
             "<b>Tableau Agent</b> pane: <b>Configure Settings → Dashboard Q&amp;A → Configure Business Preferences</b>")
    h = ["<h1>Business Preferences (Tableau Agent)</h1>",
         f"<p>These tell Tableau Agent in Dashboard Q&amp;A how {e(company)} talks about this data: what "
         "&ldquo;worst&rdquo; means, which metric leads, which dimension to break down by first, and the counter-trend.</p>"]
    if checkpoint.get("pulse_wb_bp_embedded"):
        h += [f"<p>AIO published them inside the workbook, so they're already on. To review or edit: {where}.</p>",
              "<p>Republishing the workbook from Tableau Desktop removes them: upload "
              f'<a href="{e(name)}" download>{e(name)}</a> (next to this walkthrough) again there, '
              "with <b>Edit → Upload File</b>, then <b>Publish</b>.</p>"]
    else:
        h += ["<p>Upload the file once (about a minute):</p><ol>"
              f'<li>Download <a href="{e(name)}" download>{e(name)}</a> (it sits next to this walkthrough).</li>'
              f"<li>{where} <b>→ Edit → Upload File</b>, pick the file, then <b>Publish</b> the workbook.</li></ol>"]
    h += ["<p>Needs Tableau Cloud+ or Tableau+ (Tableau Cloud 2026.2.6 or later) and AI Access on the workbook.</p>",
          f"<pre>{e(text)}</pre>"]
    return h


def generate_walkthrough(slug, company, story_config, metric_config, build_type, checkpoint, demo_dir):
    """Generate an HTML walkthrough following the CLAUDE.md standard format.

    Supports multi-output builds: includes sections for every output that was built
    (Pulse, Next, CRMA), not just the last one. Opens directly in any browser.
    """
    import html as _html
    e = _html.escape
    dims = story_config.get("dimensions", [])
    dim_values = story_config.get("dimension_values", {})

    built_pulse = checkpoint.get("pulse_done", False) or build_type == "pulse"
    built_next = checkpoint.get("sdm_done", False) or checkpoint.get("viz_done", False) or build_type == "next"
    built_crma = bool(checkpoint.get("crma_dataset_id")) or build_type == "crma"

    primary = [mc for mc in metric_config if mc.get("is_primary")]
    supporting = [mc for mc in metric_config if not mc.get("is_primary")]
    lead_metric = primary[0]["label"] if primary else metric_config[0]["label"]
    counter = [mc for mc in metric_config if mc.get("sentiment") == "up_is_good" and not mc.get("is_primary")]

    h = []
    h.append(f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(company)} — Demo Walkthrough</title>
<style>
:root{{--bg:#fff;--text:#1a1a2e;--muted:#555;--accent:#1565c0;--border:#e0e0e0;--code-bg:#f5f5f5;--card-bg:#fafafa}}
@media(prefers-color-scheme:dark){{:root{{--bg:#0d1117;--text:#e6edf3;--muted:#8b949e;--accent:#58a6ff;--border:#30363d;--code-bg:#161b22;--card-bg:#161b22}}}}
*{{box-sizing:border-box}}body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;max-width:820px;margin:0 auto;padding:24px 20px;background:var(--bg);color:var(--text);line-height:1.7}}
h1{{font-size:1.6em;margin:2em 0 0.5em;padding-bottom:8px;border-bottom:2px solid var(--accent);color:var(--accent)}}
h2{{font-size:1.15em;margin:1.5em 0 0.4em;color:var(--text)}}
p{{margin:0.5em 0}}b{{color:var(--text)}}
.subtitle{{color:var(--muted);font-size:0.92em}}
.step{{background:var(--card-bg);border:1px solid var(--border);border-radius:8px;padding:14px 18px;margin:12px 0}}
.step h2{{margin:0 0 8px;font-size:1.05em}}
pre{{background:var(--code-bg);border:1px solid var(--border);border-radius:6px;padding:14px;font-size:0.85em;overflow-x:auto;white-space:pre-wrap;line-height:1.5}}
ul{{padding-left:1.5em}}li{{margin:4px 0}}
.badge{{display:inline-block;font-size:0.75em;padding:2px 8px;border-radius:10px;background:var(--accent);color:#fff;vertical-align:middle;margin-left:6px}}
@media print{{body{{max-width:100%;padding:12px}}h1{{break-before:page}}.step{{break-inside:avoid}}}}
</style></head><body>""")

    if checkpoint.get("template_warning"):
        h.append(f'<div class="step"><b>Note:</b> {e(checkpoint["template_warning"])}</div>')
    # ── Section 1: Demo Scenario ─────────────────────────────────────────────
    h.append(f"<h1>Demo Scenario</h1>")
    h.append(f"<h2>About {e(company)}</h2>")
    overview = story_config.get("company_overview", story_config.get("story_summary", ""))
    h.append(f"<p>{e(overview)}</p>")

    products = story_config.get("products_services", [])
    if products:
        h.append(f"<p><b>Products &amp; Services:</b> {e(', '.join(products))}</p>")
    territories = story_config.get("territories_regions", [])
    if territories:
        h.append(f"<p><b>Territories &amp; Regions:</b> {e(', '.join(territories))}</p>")
    kpis = story_config.get("key_kpis", [])
    if kpis:
        h.append(f"<p><b>Key Industry KPIs:</b> {e(', '.join(kpis))}</p>")
    initiatives = story_config.get("strategic_initiatives", [])
    if initiatives:
        h.append(f"<p><b>Strategic Initiatives:</b> {e('; '.join(initiatives))}</p>")

    h.append(f"<h2>Audience &amp; Story</h2>")
    audience = story_config.get("audience_context", story_config.get("audience", ""))
    if audience:
        h.append(f"<p><b>Audience:</b> {e(audience)}</p>")
    h.append(f"<p>{e(story_config.get('story_summary', ''))}</p>")
    signal = story_config.get("signal_description", "")
    if signal:
        h.append(f"<p><b>Signal:</b> {e(signal)}</p>")
    if dims:
        dim_parts = []
        for d in dims:
            vals = dim_values.get(d, [])
            dim_parts.append(f"{d} ({', '.join(vals)})" if vals else d)
        h.append(f"<p><b>Dimensions:</b> {e('; '.join(dim_parts))}</p>")

    # ── Section 2: Metrics Reference ─────────────────────────────────────────
    h.append(f"<h1>Metrics Reference</h1>")
    h.append("<p class='subtitle'>Each metric below includes its definition and why it matters. Primary metrics show the main signal; supporting metrics explain the cause or consequence.</p>")
    for mc in metric_config:
        role = ' <span class="badge">Primary</span>' if mc.get("is_primary") else ""
        desc = mc.get("description", "")
        agg = mc.get("agg", "Average")
        sentiment = "higher is better" if mc.get("sentiment") == "up_is_good" else "lower is better"
        h.append(f"<h2>{e(mc['label'])}{role}</h2>")
        h.append(f"<p><b>What it measures:</b> {e(desc)} Aggregation: {e(agg)}. Direction: {sentiment}.</p>")
        h.append(f"<p><b>Why it matters:</b> {e(mc.get('why_it_matters', ''))}</p>")

    # ── Section 3: Pulse — Demo Click Path ───────────────────────────────────
    if built_pulse:
        h.append(f"<h1>Tableau Pulse — Demo Click Path</h1>")
        h.append("<p class='subtitle'>Each step shows the action to take in Pulse followed by what the audience will see.</p>")
        _pulse_arc_at = len(h)   # the arc note needs the step count, known after the steps are built
        h.append(_shot(checkpoint, "pulse_workbook", "The Tableau workbook",
                       "The workbook published with the metrics (Pulse metric tiles and the supporting charts)."))
        steps = [
            ("Opening — Surface Level",
             f"Open the {company} metric group in Pulse",
             f"The {lead_metric} sparkline shows a recent decline, with a red comparison arrow vs. prior period. "
             f"Other metrics ({', '.join(mc['label'] for mc in metric_config[1:3])}) are visible but the primary signal is in {lead_metric}."),
        ]
        if dims:
            d0_vals = dim_values.get(dims[0], [])
            worst_hint = f" (e.g. {d0_vals[0]})" if d0_vals else ""
            steps.append((f"Drill 1 — {dims[0]}", f"Click into {lead_metric} and filter by {dims[0]}",
                          f"One {dims[0].lower()} segment{worst_hint} is declining significantly faster than the overall average."))
        if len(dims) >= 2:
            d1_vals = dim_values.get(dims[1], [])
            worst_d1 = f" (e.g. {d1_vals[0]})" if d1_vals else ""
            steps.append((f"Drill 2 — {dims[1]}", f"Within the worst {dims[0].lower()}, break down by {dims[1]}",
                          f"The decline is concentrated in a specific {dims[1].lower()} segment{worst_d1}, compounding the effect."))
        if supporting:
            steps.append((f"Root Cause — {supporting[0]['label']}", f"Switch to {supporting[0]['label']}",
                          f"This supporting metric shows a lagged decline, confirming the root cause: {supporting[0].get('why_it_matters', 'it drives the primary metric')}."))
        if len(supporting) >= 2:
            steps.append((f"Leading Indicator — {supporting[1]['label']}", f"Check {supporting[1]['label']}",
                          f"This metric moved first — it's the leading indicator that preceded the decline in {lead_metric}."))
        if counter:
            steps.append(("Counter-Trend", f"Switch to {counter[0]['label']}",
                          f"{counter[0]['label']} is actually improving while {lead_metric} declines — this masks the severity of the problem in the overall average."))
        if len(dims) >= 3:
            steps.append((f"At-Risk Identification — {dims[2]}", f"Filter to the worst segment and break down by {dims[2]}",
                          f"Specific entities emerge as highest-risk, ready for targeted outreach or intervention."))
        steps.append(("Action / Summary", "Summarize findings and discuss next steps",
                       f"The audience now sees the signal ({lead_metric} declining), where it's worst ({dims[0] if dims else 'segment'}), "
                       f"the root cause ({supporting[0]['label'] if supporting else 'supporting metric'}), "
                       f"and can identify at-risk entities for action."))
        h.insert(_pulse_arc_at, walkthrough_tips.arc_html(len(steps)))
        for title, action, sees in steps:
            h.append(f'<div class="step"><h2>{e(title)}</h2><p><b>Action:</b> {e(action)}</p><p><b>Audience sees:</b> {e(sees)}</p>'
                     + walkthrough_tips.extras_html(title, "pulse") + '</div>')

    # ── Pulse Discover Questions ──────────────────────────────────────────────
    if built_pulse:
        discover = checkpoint.get("pulse_discover_results", [])
        if discover:
            h.append(f"<h1>Pulse Discover Questions</h1>")
            h.append("<p class='subtitle'>Each question was asked to Pulse Discover at build time. Responses are live AI-generated answers based on the actual demo data.</p>")
            for i, dr in enumerate(discover):
                h.append(f'<div class="step"><h2>Q{i+1} — {e(dr.get("metric", ""))}</h2>')
                h.append(f'<p><b>Ask:</b> &ldquo;{e(dr["question"])}&rdquo;</p>')
                h.append(f'<p><b>Expected response:</b> {e(dr.get("answer", "(no response captured)"))}</p></div>')

    # ── Setting Up Goal Lines ─────────────────────────────────────────────────
    if built_pulse:
        goals = [mc for mc in metric_config if mc.get("goal")]
        if goals:
            h.append(f"<h1>Setting Up Goal Lines</h1>")
            h.append("<p>The datasource includes target columns for easy goal setup in the Pulse UI:</p><ul>")
            for mc in goals:
                g = mc["goal"]
                h.append(f'<li>{e(mc["label"])}: select &ldquo;{e(g.get("field", ""))}&rdquo; → target {g.get("value", "")} → direction: {e(g.get("direction", "above"))}</li>')
            h.append("</ul><p>To set up: Open metric → Edit → Goals → Select field from data → Choose the target column → Set direction.</p>")

    # ── Business Preferences for the Pulse workbook (Tableau Agent) ──────────
    if built_pulse and checkpoint.get("pulse_wb_luid"):
        h.extend(workbook_bp_section_html(slug, company, story_config, metric_config, checkpoint, demo_dir))

    # ── Section 4: Tableau Next — Concierge Prompts ──────────────────────────
    if built_next:
        h.extend(concierge_section_html(checkpoint, metric_config, story_config))

    # ── Presenter Tips (after the click path / Concierge prompts) ────────────
    if built_pulse or built_next:
        h.extend(walkthrough_tips.tips_html())

    # ── Business Preferences (Next only) ─────────────────────────────────────
    if built_next:
        h.append(f"<h1>Business Preferences (SDM)</h1>")
        sdm_name = checkpoint.get("sdm_api", "[SDM name]")
        bp_text = checkpoint.get("business_preferences", "")
        if not bp_text:
            bp_text = generate_business_preferences(
                company, story_config, metric_config,
                story_config.get("dimension_values", dim_values))
            checkpoint["business_preferences"] = bp_text
        if checkpoint.get("sdm_enhanced"):
            h.append(f"<p>These business preferences were <b>automatically deployed</b> to the SDM <code>{e(sdm_name)}</code>. To review or edit: <b>Data 360 → Semantic Model → {e(sdm_name)} → AI Optimization → Manage Business Preferences</b></p>")
        else:
            h.append(f"<p>Copy the text below and paste into: <b>Data 360 → Semantic Model → {e(sdm_name)} → AI Optimization → Manage Business Preferences</b></p>")
        h.append(f"<pre>{e(bp_text)}</pre>")

    # ── Section 5: CRM Analytics — Dashboard Navigation ──────────────────────
    if built_crma:
        h.append(f"<h1>CRM Analytics — Dashboard Navigation</h1>")
        h.append(f"<p>The CRM Analytics dashboard for {e(company)} provides an interactive overview with KPI tiles, trend charts, bar charts, and filters.</p>")
        h.append(_shot(checkpoint, "crma_dashboard", "The CRM Analytics dashboard"))
        h.append(f"<h2>KPI Row</h2>")
        kpi_text = ", ".join([mc["label"] for mc in metric_config[:5]])
        h.append(f"<p>The top row shows at-a-glance numbers for: {e(kpi_text)}.</p>")
        h.append(f"<h2>Charts</h2>")
        h.append(f"<p><b>Trend Chart:</b> Shows {e(lead_metric)} over time, broken down by {e(dims[1] if len(dims) >= 2 else 'segment')}.</p>")
        h.append(f"<p><b>Bar Chart:</b> Ranks {e(dims[0] if dims else 'segments')} by {e(lead_metric)} to show where performance is weakest.</p>")
        if len(metric_config) >= 2:
            h.append(f"<p><b>Scatter Chart:</b> Plots {e(metric_config[0]['label'])} vs {e(metric_config[1]['label'])} to reveal correlation patterns.</p>")
        if dims:
            h.append(f"<h2>Filters</h2>")
            h.append(f"<p>Use the filter dropdowns at the top to narrow by: {e(', '.join(dims[:3]))}. Start broad, then filter to the worst segment to reveal the story.</p>")

    h.extend(data_apps_section_html(slug, demo_dir))
    h.append("</body></html>")

    path = os.path.join(demo_dir, f"{slug}_demo_walkthrough.html")
    from walkthrough_nav import add_nav
    with open(path, "w", encoding="utf-8") as f:
        f.write(add_nav("\n".join(h)))
    return path


# ---------------------------------------------------------------------------
# CSV build
# ---------------------------------------------------------------------------

_csv_written = {}   # csv path -> id() of the DataFrame last written there


def csv_build(build_id, df, slug, demo_dir, q):
    """Write the demo CSV. The CSV step and each platform build all call this; the same
    data is written (and logged) once per run."""
    csv_path = os.path.join(demo_dir, f"{slug}_{TODAY.strftime('%Y%m%d')}.csv")
    if _csv_written.get(csv_path) == id(df) and os.path.exists(csv_path):
        return csv_path
    progress(q, "csv", "Exporting CSV...", 10)
    df.to_csv(csv_path, index=False)
    _csv_written.clear()          # one entry: the run in flight (keeps no old frames' ids around)
    _csv_written[csv_path] = id(df)
    progress(q, "csv", f"CSV exported: {len(df)} rows", 15)
    return csv_path


# ---------------------------------------------------------------------------
# Pulse build
# ---------------------------------------------------------------------------

def pulse_number_format(mc):
    """The Pulse number format for a metric: percent for 0-1 rates (Pulse shows 0.85 as 85%), currency for money
    (USD), else a plain number. The enum is NUMBER_FORMAT_TYPE_PERCENT: NUMBER_FORMAT_TYPE_PERCENTAGE is what the API
    rejects, which is why Pulse metrics were all plain numbers until 2026-12-07."""
    unit = metric_unit(mc)
    return {"percent": "NUMBER_FORMAT_TYPE_PERCENT", "currency": "NUMBER_FORMAT_TYPE_CURRENCY"}.get(unit, "NUMBER_FORMAT_TYPE_NUMBER")


def pulse_index_wait(rows):
    """Seconds to wait for Tableau Cloud to index a published datasource before creating metrics:
    30 s up to 50k rows, then 30 s per additional 50k (about 2.5 minutes at 250k)."""
    return 30 + 30 * (max(0, rows - 50_000) // 50_000)


def pulse_build(build_id, df, slug, company, config, metric_config, story_config, demo_dir, q, cp, build_config=None):
    import aio_http as req
    from connections import get_tableau_token, tableau_headers, tableau_pulse_headers

    csv_path = csv_build(build_id, df, slug, demo_dir, q)
    cp["csv_done"] = True
    cp["csv_path"] = csv_path
    _save_cp(cp, slug, demo_dir)

    progress(q, "publish", "Publishing datasource to Tableau Cloud...", 20)
    server, auth_token, site_id = get_tableau_token(config)
    import tableauserverclient as TSC

    # Cleanup: delete only assets this script previously created (tracked in checkpoint)
    base = config["tableau"]["server_url"].rstrip("/")
    api_ver = server.version or "3.24"
    h_pulse_std = {"x-tableau-auth": auth_token, "Accept": "application/json"}
    try:
        # Delete prior project (by ID from checkpoint)
        if cp.get("pulse_project_id"):
            try:
                server.projects.delete(cp["pulse_project_id"])
                progress(q, "cleanup", f"Deleted prior project: {cp.get('pulse_project_name', cp['pulse_project_id'])}", -1)
            except Exception:
                pass

        # Delete prior group (by ID from checkpoint)
        if cp.get("pulse_group_id"):
            try:
                req.delete(f"{base}/api/{api_ver}/sites/{site_id}/groups/{cp['pulse_group_id']}",
                           headers={"x-tableau-auth": auth_token})
                progress(q, "cleanup", f"Deleted prior group", -1)
            except Exception:
                pass

        # Delete prior Pulse definitions (by ID from checkpoint)
        for did in cp.get("pulse_def_ids", []):
            try:
                req.delete(f"{base}/api/-/pulse/definitions/{did}", headers=h_pulse_std)
                progress(q, "cleanup", f"Deleted prior definition: {did}", -1)
            except Exception:
                pass

        # Clear checkpoint tracking for Pulse assets
        for k in ("pulse_project_id", "pulse_project_name", "pulse_group_id", "pulse_group_name",
                   "pulse_def_ids", "pulse_metric_ids", "pulse_datasource_id",
                   "pulse_datasource_name", "pulse_insights_done", "pulse_discover_results"):
            cp.pop(k, None)
        _save_cp(cp, slug, demo_dir)
    except Exception as e:
        progress(q, "info", f"Cleanup partial: {e}", -1)

    from datetime import datetime as _dt
    project_name = f"{company} | {_dt.now().strftime('%Y-%m-%d %H:%M')}"
    new_project = TSC.ProjectItem(name=project_name)
    project = server.projects.create(new_project)
    cp["pulse_project_id"] = project.id
    cp["pulse_project_name"] = project_name

    from tdsx_builder import publish_hyper_for_indexing
    ds_name = slug.replace("_", " ").title()
    if len(ds_name) < 10:
        ds_name = f"{company} - {story_config.get('use_case', ds_name)}"[:80]
    ds_luid = publish_hyper_for_indexing(df, "Date", ds_name, project.id, server, demo_dir)
    cp["pulse_datasource_id"] = ds_luid
    cp["pulse_datasource_name"] = ds_name
    _save_cp(cp, slug, demo_dir)

    index_wait = pulse_index_wait(len(df))
    progress(q, "index", f"Waiting for Tableau Cloud indexing ({index_wait}s)...", 30)
    time.sleep(index_wait)

    h_pulse = tableau_pulse_headers(auth_token)
    h = tableau_headers(auth_token)
    base = config["tableau"]["server_url"].rstrip("/")
    dimensions = story_config.get("dimensions", [])

    cp["pulse_metric_ids"] = []
    cp["pulse_def_ids"] = []

    for i, mc in enumerate(metric_config):
        pct = 40 + int(20 * (i / len(metric_config)))
        progress(q, "metrics", f"Creating metric {i+1}/{len(metric_config)}: {mc['label']}...", pct)

        # Payload matches the working CLI pattern: specification wrapper with basic_specification
        is_sum = mc.get("pulse_agg") == "AGGREGATION_SUM"
        payload = {
            "name": f"{company} — {mc['label']}",
            "description": mc.get("why_it_matters", mc.get("description", "")),
            "specification": {
                "datasource": {"id": ds_luid},
                "basic_specification": {
                    "measure": {"field": mc["label"], "aggregation": mc.get("pulse_agg", "AGGREGATION_AVERAGE")},
                    "time_dimension": {"field": "Date"},
                    "filters": [],
                },
                "is_running_total": is_sum,
            },
            "representation_options": {
                "type": "NUMBER_FORMAT_TYPE_NUMBER",
                "number_units": {
                    "singular_noun": mc.get("singular", mc["label"].lower()),
                    "plural_noun": mc.get("plural", mc["label"].lower() + "s"),
                },
                # up_is_bad (and legacy down_is_good) → Pulse's DOWN_IS_GOOD
                "sentiment_type": "SENTIMENT_TYPE_DOWN_IS_GOOD" if mc.get("sentiment") in ("up_is_bad", "down_is_good") else "SENTIMENT_TYPE_UP_IS_GOOD",
            },
            "extension_options": {
                "allowed_dimensions": dimensions,
                "allowed_granularities": [
                    "GRANULARITY_BY_YEAR",
                    "GRANULARITY_BY_QUARTER",
                    "GRANULARITY_BY_MONTH",
                ],
                "offset_from_today": 0,
                "correlation_candidate_definition_ids": [],
                "use_dynamic_offset": False,
            },
            "insights_options": {"show_insights": True, "settings": []},
            "comparisons": {"comparisons": [
                {"compare_config": {"comparison": "TIME_COMPARISON_PREVIOUS_PERIOD", "comparison_period_override": []}, "index": "0"},
            ]},
        }

        r = req.post(f"{base}/api/-/pulse/definitions", headers=h_pulse, json=payload)
        if r.status_code not in (200, 201):
            progress(q, "warn", f"Metric {mc['label']} failed: {r.status_code} {r.text[:200]}", -1)
            continue

        resp = r.json()
        def_id = resp["definition"]["metadata"]["id"]
        metric_id = resp["definition"]["metrics"][0]["id"]
        cp["pulse_def_ids"].append(def_id)
        cp["pulse_metric_ids"].append(metric_id)

        patch_h = {
            "x-tableau-auth": auth_token,
            "Content-Type": "application/vnd.tableau.metricqueryservice.v1.UpdateDefinitionRequest+json",
            "Accept": "application/json",
        }
        req.patch(f"{base}/api/-/pulse/definitions/{def_id}", headers=patch_h,
                  json={"extension_options": {
                      "allowed_dimensions": dimensions,
                      "allowed_granularities": [
                          "GRANULARITY_BY_YEAR", "GRANULARITY_BY_QUARTER", "GRANULARITY_BY_MONTH",
                      ],
                      "offset_from_today": 0,
                      "correlation_candidate_definition_ids": [],
                      "use_dynamic_offset": True,
                  }})
        fmt = pulse_number_format(mc)
        if fmt != "NUMBER_FORMAT_TYPE_NUMBER":   # created as a number (the verified create); the format is an update
            r = req.patch(f"{base}/api/-/pulse/definitions/{def_id}", headers=patch_h,
                          json={"representation_options": dict(payload["representation_options"], type=fmt)})
            if r.status_code >= 300:
                progress(q, "warn", f"{mc['label']}: couldn't set its {fmt.split('_')[-1].lower()} format "
                                    f"({r.status_code}); it shows as a plain number", -1)

    _save_cp(cp, slug, demo_dir)

    progress(q, "selfheal", "Converting to self-healing dates...", 60)
    try:
        from tdsx_builder import convert_to_self_healing
        convert_to_self_healing(df, "Date", ds_name, project.id, server, demo_dir)
    except Exception as e:
        progress(q, "warn", f"Self-healing conversion skipped: {e}", -1)

    progress(q, "group", "Creating group and subscriptions...", 70)
    try:
        group_name = f"{company} | {_dt.now().strftime('%Y-%m-%d %H:%M')}"
        api_ver = "3.24"
        xml_body = f'<tsRequest><group name="{group_name}" /></tsRequest>'
        gh = {"x-tableau-auth": auth_token, "Content-Type": "application/xml", "Accept": "application/xml"}
        gr = req.post(f"{base}/api/{api_ver}/sites/{site_id}/groups", headers=gh, data=xml_body)

        import xml.etree.ElementTree as ET
        root = ET.fromstring(gr.text)
        grp = root.find(".//{http://tableau.com/api}group")
        if grp is None:
            grp = root.find(".//group")
        group_id = grp.get("id") if grp is not None else None
        cp["pulse_group_id"] = group_id
        cp["pulse_group_name"] = group_name

        if group_id:
            sub_h = {"x-tableau-auth": auth_token, "Accept": "application/json", "Content-Type": "application/json"}
            for mid in cp["pulse_metric_ids"]:
                req.post(f"{base}/api/-/pulse/subscriptions:batchCreate", headers=sub_h,
                         json={"metric_id": mid, "followers": [{"group_id": group_id}]})
    except Exception as e:
        progress(q, "warn", f"Group/subscription creation failed: {e}", -1)

    _save_cp(cp, slug, demo_dir)

    # --- Optional: Pulse Dashboard with embedded metric tiles ---
    outputs = build_config.get("outputs", {}) if build_config else {}
    if outputs.get("pulse_dashboard"):
        progress(q, "twb", "Creating Pulse Dashboard workbook...", 78)
        try:
            from twb_builder import build_twb, publish_twb, get_datasource_content_url

            ds_content_url = get_datasource_content_url(
                cp["pulse_datasource_name"], cp["pulse_project_id"], server, cp.get("pulse_datasource_id", ""))
            site_name = config["tableau"].get("site_name", "")
            server_pod = config["tableau"]["server_url"].replace("https://", "").rstrip("/")

            dims = story_config.get("dimensions", [])
            columns = [{"name": "Date", "role": "dimension", "datatype": "datetime"}]
            for d in dims:
                columns.append({"name": d, "role": "dimension", "datatype": "string"})
            for mc in metric_config:
                fmt = "percentage" if is_percent_metric(mc) else "decimal"
                columns.append({"name": mc["label"], "role": "measure", "datatype": "real", "format": fmt})

            # Build worksheets using label names (matching the published .hyper columns)
            worksheets = []
            m0 = metric_config[0]
            worksheets.append({
                "name": f"{m0['label']} Trend",
                "type": "line",
                "title": f"{m0['label']} — Monthly Trend",
                "rows_field": m0["label"], "cols_field": "Date",
                "aggregation": "Avg" if m0.get("agg") == "Average" else "Sum",
                "date_derivation": "Month-Trunc",
            })
            if dims:
                worksheets.append({
                    "name": f"{m0['label']} by {dims[0]}",
                    "type": "horizontal_bar",
                    "title": f"{m0['label']} by {dims[0]}",
                    "rows_field": dims[0], "cols_field": m0["label"],
                    "aggregation": "Avg" if m0.get("agg") == "Average" else "Sum",
                    "sort": "desc",
                })
            if len(dims) >= 2:
                worksheets.append({
                    "name": f"{m0['label']} by {dims[1]}",
                    "type": "line",
                    "title": f"{m0['label']} by {dims[1]}",
                    "rows_field": m0["label"], "cols_field": "Date",
                    "aggregation": "Avg" if m0.get("agg") == "Average" else "Sum",
                    "date_derivation": "Month-Trunc",
                    "color_field": dims[1],
                })
            if len(metric_config) >= 2:
                m1 = metric_config[1]
                worksheets.append({
                    "name": f"{m0['label']} vs {m1['label']}",
                    "type": "dual_axis",
                    "title": f"{m0['label']} vs {m1['label']}",
                    "rows_field": m0["label"], "rows_field_2": m1["label"],
                    "cols_field": "Date",
                    "aggregation": "Avg" if m0.get("agg") == "Average" else "Sum",
                    "aggregation_2": "Avg" if m1.get("agg") == "Average" else "Sum",
                    "date_derivation": "Month-Trunc",
                    "mark_1": "Bar", "mark_2": "Line",
                    "color_1": "#4E9FD1", "color_2": "#FF6B35",
                })

            # Build Pulse tiles from saved def/metric IDs
            pulse_tiles = []
            def_ids = cp.get("pulse_def_ids", [])
            met_ids = cp.get("pulse_metric_ids", [])
            for i, mc in enumerate(metric_config):
                if i < len(def_ids) and i < len(met_ids) and def_ids[i] and met_ids[i]:
                    pulse_tiles.append({"field": mc["field"], "def_id": def_ids[i], "metric_id": met_ids[i]})

            twb_config = {
                "workbook_name": f"{company} — Dashboard",
                "datasource_name": cp["pulse_datasource_name"],
                "datasource_content_url": ds_content_url,
                "server_pod": server_pod,
                "site_name": site_name,
                "output_dir": demo_dir,
                "columns": columns,
                "worksheets": worksheets,
                "pulse_tiles": pulse_tiles,
                "filters": dims[:2],
                "dashboard_name": f"{company} — Overview",
                "brand": story_config.get("brand", {"primary": "#1B3A6B", "secondary": "#4E9FD1", "border": "#bfb18c"}),
            }

            twb_path = build_twb(twb_config)
            # Tableau Agent business preferences go inside the workbook package (and in a file for a re-upload)
            bp_text = workbook_business_preferences(company, story_config, metric_config,
                                                    story_config.get("dimension_values", {}))
            bp_name = f"{slug}_workbook_business_preferences.md"
            with open(os.path.join(demo_dir, bp_name), "w") as f:
                f.write(bp_text)
            wb_luid = publish_twb(twb_path, cp["pulse_project_id"], twb_config["workbook_name"], server,
                                  business_preferences=bp_text)
            cp["pulse_twb_path"] = twb_path
            cp["pulse_wb_luid"] = wb_luid
            cp["pulse_wb_name"] = twb_config["workbook_name"]
            cp["pulse_wb_business_preferences"] = bp_name
            cp["pulse_wb_bp_embedded"] = True
            progress(q, "twb", f"Pulse Dashboard published: {wb_luid} (with Tableau Agent business preferences)", -1)
        except Exception as e:
            progress(q, "warn", f"Pulse Dashboard skipped: {e}", -1)
        _save_cp(cp, slug, demo_dir)

    # --- Pulse Discover Questions (Brief API) ---
    if cp.get("pulse_def_ids") and not cp.get("pulse_insights_done"):
        progress(q, "insights", "Capturing Pulse AI insights...", 87)
        try:
            capture_pulse_insights(server, cp, metric_config, company, q)
        except Exception as e:
            progress(q, "warn", f"Pulse insights phase failed (non-blocking): {e}", -1)
        cp["pulse_insights_done"] = True
        _save_cp(cp, slug, demo_dir)

    progress(q, "walkthrough", "Generating walkthrough document...", 90)
    wt_path = generate_walkthrough(slug, company, story_config, metric_config, "pulse", cp, demo_dir)

    server.auth.sign_out()
    from datetime import datetime as _dt
    cp["pulse_done"] = True
    cp["build_type"] = "pulse"
    cp["company"] = company
    cp["build_date"] = _dt.now().strftime("%Y-%m-%d %H:%M")
    _save_cp(cp, slug, demo_dir)
    return cp


# ---------------------------------------------------------------------------
# Tableau Next build
# ---------------------------------------------------------------------------

INGEST_WAIT_SECONDS = 20 * 60   # after the build's own 5-minute wait; live ingests have run over 15 minutes
INGEST_POLL_SECONDS = 20


def ingest_wait_budget(rows):
    """Seconds wait_for_ingest may wait: 20 minutes, plus 1 minute per 10k rows past 100k
    (a 52k-row load was still running after 4 minutes, so 250k rows can run past 20)."""
    return INGEST_WAIT_SECONDS + 60 * (max(0, (rows or 0) - 100_000) // 10_000)


def wait_for_ingest(config, cp, q, budget=None, poll=INGEST_POLL_SECONDS, sleep=time.sleep):
    """Wait until the build's Data Cloud ingest job has finished, then return its state.

    The ingest step stops waiting after 5 minutes so the SDM, vizzes and dashboard can be built
    while the rows load. Anything that reads the data (Concierge capture, the post-build row
    check) must wait for the job first, or it sees an empty table and a good build reads as
    "0 rows, failed". Returns "JobComplete", "Failed", the last state seen if the budget ran
    out, or "unknown" if there is no job to check. Saves the result in cp["ingest_state"].
    """
    if budget is None:
        budget = ingest_wait_budget(cp.get("rows_sent"))
    state = cp.get("ingest_state", "")
    job_id = cp.get("ingest_job_id")
    if state in ("JobComplete", "Failed"):
        return state
    if not job_id:
        return "unknown"

    import aio_http as req
    from connections import get_sf_token, get_dc_token, dc_headers
    try:
        sf_token, sf_instance = get_sf_token(config)
        dc_token, dc_domain = get_dc_token(sf_token, sf_instance)
    except Exception as e:
        progress(q, "ingest", f"Couldn't check the ingest job ({str(e)[:120]})", -1)
        return state or "unknown"

    url, h = f"https://{dc_domain}/api/v1/ingest/jobs/{job_id}", dc_headers(dc_token)
    waited = 0
    while True:
        try:
            r = req.get(url, headers=h, timeout=30)
            if r.ok:
                state = r.json().get("state", "") or state
        except Exception:
            pass                                    # a failed status check isn't a failed job
        if state in ("JobComplete", "Failed"):
            break
        if waited >= budget:
            break
        if waited == 0:
            progress(q, "ingest", f"Data is still loading ({state or 'in progress'}) — waiting for it before "
                                  "checking the data...", -1)
        sleep(poll)
        waited += poll
        if waited % 120 == 0:
            progress(q, "ingest", f"Still loading... {state or 'in progress'} ({waited // 60} min)", -1)

    if state == "JobComplete" and waited:
        progress(q, "ingest", f"Data load finished after {waited // 60} min {waited % 60} s more", -1)
    elif state == "Failed":
        cp["ingest_done"] = False      # so running the build again re-sends the rows (an upsert, safe to repeat)
    cp["ingest_state"] = state
    return state


INGEST_OPEN_STATES = ("Open", "UploadComplete", "InProgress")


def _ingest_job_state(dc_domain, dch, job_id):
    """The job's state, or None when the status check itself failed (an error response or a
    dropped connection). A failed check isn't a failed job: callers keep polling."""
    import aio_http as req
    try:
        r = req.get(f"https://{dc_domain}/api/v1/ingest/jobs/{job_id}", headers=dch, timeout=30)
        return r.json().get("state", "") if r.ok else None
    except Exception:
        return None


def _open_ingest_jobs(dc_domain, dch, object_name):
    """Ingest jobs on this object that are still open, uploading or running."""
    import aio_http as req
    try:
        r = req.get(f"https://{dc_domain}/api/v1/ingest/jobs", headers=dch, params={"limit": 100}, timeout=30)
        jobs = r.json().get("data", []) if r.ok else []
    except Exception:
        return []
    return [j for j in jobs if j.get("object") == object_name and j.get("state") in INGEST_OPEN_STATES]


def _clear_previous_ingest(dc_domain, dch, cp, object_name, q, sleep=time.sleep, budget=INGEST_WAIT_SECONDS,
                           poll=INGEST_POLL_SECONDS, include_listed=False):
    """Make way for a new ingest job. Data Cloud allows one open job per object, so a build resumed
    while its earlier job was still loading failed with 409 Conflict. This build's earlier job
    (cp["ingest_job_pending"]) is waited for when it is loading, and aborted when its upload never
    finished ("Open"). With include_listed (after a 409), other open jobs on the object are waited
    for too; an "Open" job AIO didn't create is left alone and the build stops with a clear message.
    The new job then loads this run's rows (an upsert on Record ID, so the earlier rows are replaced)."""
    import aio_http as req
    mine = cp.get("ingest_job_pending")
    jobs = {}
    if mine:
        state = _ingest_job_state(dc_domain, dch, mine)
        if state in INGEST_OPEN_STATES or state is None:
            jobs[mine] = state
    if include_listed:
        for j in _open_ingest_jobs(dc_domain, dch, object_name):
            jobs.setdefault(j["id"], j.get("state"))

    for job_id, state in jobs.items():
        if state == "Open":
            if job_id != mine:
                raise RuntimeError(f"Another data load ({job_id}) is open on '{object_name}' and wasn't started by "
                                   "this build. Close or abort it in Data Cloud, then run the build again.")
            r = req.patch(f"https://{dc_domain}/api/v1/ingest/jobs/{job_id}", headers=dch,
                          json={"state": "Aborted"}, timeout=30)
            progress(q, "ingest", f"Aborted this build's unfinished earlier data load ({job_id})"
                     + ("" if r.ok else f" — abort returned {r.status_code}"), -1)
            continue
        progress(q, "ingest", f"An earlier data load for this demo is still running ({state or 'checking'}) — "
                              "waiting for it to finish first...", -1)
        waited = 0
        while state not in ("JobComplete", "Failed", "Aborted"):
            if waited >= budget:
                raise RuntimeError(f"An earlier data load ({job_id}) is still running after {budget // 60} min. "
                                   "Run the build again once it finishes.")
            sleep(poll)
            waited += poll
            state = _ingest_job_state(dc_domain, dch, job_id) or state
        progress(q, "ingest", f"Earlier data load finished ({state}) — loading this run's data", -1)
    cp.pop("ingest_job_pending", None)


def _create_ingest_job(dc_domain, dch, job_payload, cp, q, sleep=time.sleep, **wait_kw):
    """POST a new ingest job. Retries while a new schema propagates (404), and on 409 Conflict
    (a job already open on the object) clears the way once, then retries."""
    import aio_http as req
    url = f"https://{dc_domain}/api/v1/ingest/jobs"
    cleared = False
    for _retry in range(6):
        r_job = req.post(url, headers=dch, json=job_payload)
        if r_job.status_code == 404:
            progress(q, "ingest", f"Schema not ready yet, retrying in 15s... ({_retry+1}/5)", 25)
            sleep(15)
            continue
        if r_job.status_code == 409 and not cleared:
            progress(q, "ingest", "A data load is already open on this object — checking it...", -1)
            _clear_previous_ingest(dc_domain, dch, cp, job_payload["object"], q, sleep=sleep,
                                   include_listed=True, **wait_kw)
            cleared = True
            continue
        r_job.raise_for_status()
        return r_job.json()["id"]
    r_job.raise_for_status()
    raise RuntimeError(f"Couldn't create the ingest job: {r_job.status_code} {r_job.text[:300]}")


def _validate_next_build(config, cp, metric_config, q, sleep=time.sleep, ingest_budget=None):
    """Post-build validation: query SDM, check metrics and vizzes have data."""
    import aio_http as req
    from connections import get_sf_token, sf_headers

    checks_passed = 0
    checks_failed = 0
    checks_total = 0
    checks_pending = []

    try:
        sf_token, sf_instance = get_sf_token(config)
        h = sf_headers(sf_token)
    except Exception as e:
        progress(q, "validate", f"SKIP — could not authenticate: {e}", -1)
        return

    sdm_api = cp.get("sdm_api", "")
    do_api = cp.get("do_api", "")

    # 1. Query the SDM to verify data is accessible
    progress(q, "validate", "Checking SDM data query...", -1)
    checks_total += 1
    try:
        first_meas = ""
        first_dim = ""
        for k, v in cp.get("measurement_map", {}).items():
            first_meas = v
            break
        for k, v in cp.get("dim_field_map", {}).items():
            if k.lower() not in ("date", "record_id", "entity_id", "day_offset", "record id", "entity id"):
                first_dim = v
                break

        dlo_name = cp.get("dlo_name", "")
        if first_meas and dlo_name:
            # The build already waited before Concierge (ingest_budget=0): just re-check the state
            ingest_state = wait_for_ingest(config, cp, q, budget=ingest_budget, sleep=sleep)

            def count_rows():
                r = req.post(f"{sf_instance}/services/data/v62.0/ssot/queryv2",
                             headers=h, json={"sql": f'SELECT COUNT(*) as cnt FROM {dlo_name}'}, timeout=30)
                if not r.ok:
                    raise RuntimeError(r.text[:200])
                resp = r.json()
                data = resp.get("data", resp) if isinstance(resp, dict) else resp
                # queryv2 returns rows as lists ([[24000]]); older shape was dicts
                row = data[0] if data else None
                n = row.get("cnt", 0) if isinstance(row, dict) else row[0] if isinstance(row, list) and row else 0
                return int(n or 0)

            if ingest_state == "Failed":
                progress(q, "validate", "✗ The Data Cloud ingest job failed — the dashboard has no data. "
                                        "Run the build again to resume from the ingest step.", -1)
                checks_failed += 1
            elif ingest_state != "JobComplete" and cp.get("ingest_job_id"):
                # Still loading after the wait: not a failure, just not checkable yet
                checks_pending.append("data")
                progress(q, "validate", f"… Data is still loading ({ingest_state or 'in progress'}) — the row "
                                        "check is skipped. The dashboard fills in when the load finishes.", -1)
            else:
                # Rows can take a minute or two to show in queries after the job completes
                row_count = count_rows()
                for _ in range(6):
                    if row_count > 0:
                        break
                    sleep(20)
                    row_count = count_rows()
                if row_count > 0:
                    progress(q, "validate", f"✓ SDM query returned {row_count} rows", -1)
                    checks_passed += 1
                    sent = cp.get("rows_sent") or 0
                    if sent and row_count > sent * 1.05:
                        progress(q, "warn", f"⚠ The table holds {row_count:,} rows but this build sent {sent:,}. "
                                            f"{row_count - sent:,} are left from an earlier build of this demo "
                                            "(the load updates matching Record IDs and never deletes the rest), "
                                            "so metrics mix old and new data. Delete the demo's data stream in "
                                            "Data Cloud and rebuild for a clean table.", -1)
                else:
                    progress(q, "validate", "✗ SDM query returned 0 rows after the data load finished", -1)
                    checks_failed += 1
        else:
            progress(q, "validate", "SKIP — no measurement or DO found for query check", -1)
    except Exception as e:
        progress(q, "validate", f"✗ SDM query failed: {str(e)[:200]}", -1)
        checks_failed += 1

    # 2. Check each metric renders (GET metric, check for non-null value)
    for mtc_api in cp.get("metric_apis", []):
        checks_total += 1
        try:
            r = req.get(
                f"{sf_instance}/services/data/v66.0/ssot/semantic/models/{sdm_api}/metrics/{mtc_api}?minorVersion=12",
                headers=h, timeout=15)
            if r.ok:
                mtc_data = r.json()
                label = mtc_data.get("label", mtc_api)
                progress(q, "validate", f"✓ Metric '{label}' exists in SDM", -1)
                checks_passed += 1
            else:
                progress(q, "validate", f"✗ Metric '{mtc_api}' not found: {r.status_code}", -1)
                checks_failed += 1
        except Exception as e:
            progress(q, "validate", f"✗ Metric '{mtc_api}' check error: {str(e)[:100]}", -1)
            checks_failed += 1

    # 3. Check Display Date calc dim exists
    checks_total += 1
    dd_api = cp.get("display_date_api", "")
    if dd_api:
        try:
            r = req.get(
                f"{sf_instance}/services/data/v65.0/ssot/semantic/models/{sdm_api}/calculated-dimensions/{dd_api}",
                headers=h, timeout=15)
            if r.ok:
                progress(q, "validate", f"✓ Display Date calc dim exists: {dd_api}", -1)
                checks_passed += 1
            else:
                progress(q, "validate", f"✗ Display Date not found (API returned {r.status_code}) — dates will show raw values", -1)
                checks_failed += 1
        except Exception as e:
            progress(q, "validate", f"✗ Display Date check error: {str(e)[:100]}", -1)
            checks_failed += 1
    else:
        progress(q, "validate", "✗ Display Date was not created — metrics will show raw dates from data generation", -1)
        checks_failed += 1

    # 4. Check each viz exists and has a valid data source
    for viz_api in cp.get("viz_apis", []):
        checks_total += 1
        try:
            r = req.get(
                f"{sf_instance}/services/data/v66.0/tableau/visualizations/{viz_api}?minorVersion=12",
                headers=h, timeout=15)
            if r.status_code == 422:
                # Table-layout vizzes (fit-to-width tables) can only be read on v67.0
                r = req.get(
                    f"{sf_instance}/services/data/v67.0/tableau/visualizations/{viz_api}?minorVersion=14",
                    headers=h, timeout=15)
            if r.ok:
                viz_data = r.json()
                label = viz_data.get("label", viz_api)
                ds = viz_data.get("dataSource", "")
                if ds:
                    progress(q, "validate", f"✓ Viz '{label}' exists, dataSource: {ds}", -1)
                    checks_passed += 1
                else:
                    progress(q, "validate", f"✗ Viz '{label}' has no dataSource — will show no data", -1)
                    checks_failed += 1
            else:
                progress(q, "validate", f"✗ Viz '{viz_api}' not found: {r.status_code}", -1)
                checks_failed += 1
        except Exception as e:
            progress(q, "validate", f"✗ Viz '{viz_api}' check error: {str(e)[:100]}", -1)
            checks_failed += 1

    # 5. Check dashboard exists
    if cp.get("dash_api"):
        checks_total += 1
        try:
            r = req.get(
                f"{sf_instance}/services/data/v66.0/tableau/dashboards/{cp['dash_api']}?minorVersion=12",
                headers=h, timeout=15)
            if r.ok:
                progress(q, "validate", f"✓ Dashboard exists: {cp['dash_api']}", -1)
                checks_passed += 1
            else:
                progress(q, "validate", f"✗ Dashboard not found: {r.status_code}", -1)
                checks_failed += 1
        except Exception as e:
            progress(q, "validate", f"✗ Dashboard check error: {str(e)[:100]}", -1)
            checks_failed += 1

    # 6. Verify SDM has data objects with measurements
    checks_total += 1
    try:
        if sdm_api and do_api:
            r = req.get(
                f"{sf_instance}/services/data/v65.0/ssot/semantic/models/{sdm_api}/data-objects/{do_api}",
                headers=h, timeout=15)
            if r.ok:
                do_data = r.json()
                meas_count = len(do_data.get("semanticMeasurements", []))
                dim_count = len(do_data.get("semanticDimensions", []))
                progress(q, "validate", f"✓ SDM data object verified: {meas_count} measurements, {dim_count} dimensions", -1)
                checks_passed += 1
            else:
                progress(q, "validate", f"✗ SDM data object not found: {r.status_code}", -1)
                checks_failed += 1
    except Exception as e:
        progress(q, "validate", f"✗ SDM data object check error: {str(e)[:200]}", -1)
        checks_failed += 1

    # 7. Check for generic dimension values in the CSV (fast, no API dependency)
    user_dims = cp.get("story", {}).get("dimensions", [])
    csv_path = cp.get("csv_path", "")
    if user_dims and csv_path and os.path.exists(csv_path):
        checks_total += 1
        generic_dims = []
        try:
            df_check = _pd().read_csv(csv_path, nrows=500)
            for dim_name in user_dims:
                col = None
                for c in df_check.columns:
                    if c.lower().replace(" ", "_").replace("-", "_") == dim_name.lower().replace(" ", "_").replace("-", "_"):
                        col = c
                        break
                if col is None:
                    continue
                values = df_check[col].dropna().unique().tolist()
                if not values:
                    continue
                dim_base = re.sub(r'[^a-z]', '', dim_name.lower())
                generic_count = 0
                for v in values:
                    v = str(v)
                    if len(v) <= 2:
                        generic_count += 1
                    else:
                        v_stripped = re.sub(r'[\s_]*\d+$', '', v).strip()
                        v_clean = re.sub(r'[^a-z]', '', v_stripped.lower())
                        if v_clean == dim_base or (v_clean.startswith(dim_base[:6]) and len(v_clean) <= len(dim_base) + 2):
                            generic_count += 1
                if generic_count > len(values) / 2:
                    generic_dims.append(f"{dim_name} ({', '.join(str(v) for v in values[:3])}...)")

            if generic_dims:
                progress(q, "validate", f"✗ Generic dimension values detected: {'; '.join(generic_dims)} — re-run with Detailed research depth", -1)
                checks_failed += 1
            else:
                progress(q, "validate", f"✓ Dimension values are company-specific ({len(user_dims)} dimensions checked)", -1)
                checks_passed += 1
        except Exception as e:
            progress(q, "validate", f"⚠ Dimension value check skipped: {str(e)[:150]}", -1)

    # Summary
    summary = f"Validation complete: {checks_passed}/{checks_total} passed"
    if checks_failed:
        summary += f", {checks_failed} failed"
        progress(q, "validate", f"⚠ {summary}", -1)
    elif checks_pending:
        progress(q, "validate", f"✓ {summary} — {len(checks_pending)} still loading, nothing failed", -1)
    else:
        progress(q, "validate", f"✓ {summary} — all assets verified", -1)


def _cleanup_assets(asset_list, api_base, headers, asset_type, q):
    """Delete previously created assets before recreating. Skips 404s silently."""
    import aio_http as req
    for name in list(asset_list):
        try:
            r = req.delete(f"{api_base}/{name}", headers=headers)
            if r.status_code in (204, 200):
                progress(q, "cleanup", f"Deleted prior {asset_type}: {name}", -1)
            elif r.status_code == 404:
                pass
        except Exception:
            pass
    asset_list.clear()


def next_build(build_id, df, slug, company, config, metric_config, story_config, demo_dir, q, cp, build_config=None):
    import aio_http as req
    from connections import get_sf_token, get_dc_token, sf_headers, dc_headers

    csv_path = csv_build(build_id, df, slug, demo_dir, q)
    cp["csv_done"] = True
    cp["csv_path"] = csv_path
    _save_cp(cp, slug, demo_dir)

    sf = config["salesforce"]
    sf_token, sf_instance = get_sf_token(config)
    h = sf_headers(sf_token)

    # --- Phase 2: Schema + Stream ---
    if not cp.get("streams_done"):
        progress(q, "schema", "Registering schema with Data Cloud...", 10)
        connector_name = sf.get("ingestion_connector_name", "analytics_builder_demo")
        connector_id = sf.get("connector_sf_id", "")
        connector_uuid = sf.get("connector_uuid_name", "")

        # Always auto-discover the connector on the CURRENT org (config may have stale IDs from a different org)
        r = req.get(f"{sf_instance}/services/data/v62.0/ssot/connections",
                    headers=h, params={"connectorType": "IngestApi", "limit": 100})
        conns = r.json().get("connections", []) if r.ok else []
        connector_id = ""
        connector_uuid = ""
        for c in conns:
            cname = c.get("name", "")
            if connector_name and connector_name in cname:
                connector_id = c.get("id", "")
                connector_uuid = cname
                break
        if not connector_id and conns:
            connector_id = conns[0].get("id", "")
            connector_uuid = conns[0].get("name", "")
            progress(q, "info", f"Using connector: {connector_uuid}", -1)
        if not connector_id:
            raise RuntimeError(
                f"No Ingest API connector found on this org ({sf_instance}). "
                "Create one in Salesforce Setup → Data Cloud → External Integrations → Ingestion API → New."
            )

        schema_name = short_schema_name(slug)
        fields = [{"name": "Record ID", "dataType": "Text", "isPrimaryKey": True}]
        fields.append({"name": "Date", "dataType": "Date"})
        fields.append({"name": "Day_Offset", "dataType": "Number"})
        fields.append({"name": "Entity ID", "dataType": "Text"})
        for dim in story_config.get("dimensions", []):
            fields.append({"name": dim, "dataType": "Text"})
        for mc in metric_config:
            fields.append({"name": mc["label"], "dataType": "Number"})

        schema_fields = [{"name": clean_field_name(f["name"]),
                          "label": clean_field_name(f["name"]),
                          "dataType": f["dataType"]}
                         for f in fields]

        # Check if schema already exists — if so, skip PUT entirely
        r_schema = req.get(f"{sf_instance}/services/data/v62.0/ssot/connections/{connector_id}/schema", headers=h)
        existing = r_schema.json() if r_schema.ok else {"schemas": []}
        existing_schemas = existing.get("schemas", []) if isinstance(existing, dict) else []
        base_schema_name = schema_name
        schema_name, schema_exists = pick_schema_name(
            base_schema_name, [f["name"] for f in schema_fields], existing_schemas)
        if schema_name != base_schema_name:
            progress(q, "info", f"Schema '{base_schema_name}' exists with different fields (an earlier build of "
                                f"this demo) — using '{schema_name}' for this story", -1)
        cp["schema_name"] = schema_name
        cp["schema_fields_sig"] = schema_signature(story_config, metric_config)

        if not schema_exists:
            new_schema = {"name": schema_name, "label": schema_name,
                          "schemaType": "IngestApi", "fields": schema_fields}
            r_put = req.put(f"{sf_instance}/services/data/v62.0/ssot/connections/{connector_id}/schema",
                            headers=h, json={"schemas": [new_schema]})
            if not r_put.ok:
                raise RuntimeError(f"Schema registration failed: {r_put.text[:300]}")
        else:
            progress(q, "info", f"Schema '{schema_name}' already exists — reusing", -1)

        progress(q, "stream", "Creating data stream...", 15)
        time.sleep(5)  # Schema propagation delay — stream creation fails without this
        # connector_uuid already resolved above

        # Stream creation: only include the PK field in DLO — other fields auto-discovered from schema
        pk_field = fields[0]  # Record ID is always first
        stream_payload = {
            "name": schema_name, "label": schema_name,
            "datasource": connector_uuid[:10],
            "datastreamType": "INGESTAPI",
            "connectorInfo": {"connectorType": "IngestApi",
                              "connectorDetails": {"name": connector_uuid,
                                                   "events": [schema_name]}},
            "dataLakeObjectInfo": {
                "label": schema_name,
                "category": "Other",
                "dataspaceInfo": [{"name": "default"}],
                "dataLakeFieldInputRepresentations": [
                    {"name": pk_field["name"].replace(" ", "_").lower(),
                     "label": pk_field["name"].replace(" ", "_").lower(),
                     "dataType": "Text", "isPrimaryKey": True},
                ],
                "eventDateTimeFieldName": "",
                "recordModifiedFieldName": "",
            },
            "mappings": [],
        }

        r_stream = req.post(f"{sf_instance}/services/data/v62.0/ssot/data-streams",
                            headers=h, json=stream_payload)
        if r_stream.status_code not in (200, 201):
            # Try to find an existing stream — "already in use" means the schema/DLO exists
            progress(q, "stream", f"Stream creation returned {r_stream.status_code} — checking for existing stream...", -1)
            r_list = req.get(f"{sf_instance}/services/data/v62.0/ssot/data-streams", headers=h)
            streams_resp = r_list.json()
            stream_list = streams_resp.get("dataStreams", []) if isinstance(streams_resp, dict) else streams_resp
            found = False
            # Search by schema name OR DLO name (stream names have connector prefix + hash suffix)
            schema_lower = schema_name.lower().replace("_", "")
            # Streams are named "{connector}_{schema}_{HASH8}". Look for exactly this schema's stream
            # first, so '{slug}' never picks up the stream of '{slug}_{hash}' (or the reverse)
            _exact = re.compile(r"(^|_)" + re.escape(schema_name.lower()) + r"_[0-9a-f]{8}$")
            stream_list = sorted((s for s in stream_list if isinstance(s, dict)),
                                 key=lambda s: 0 if _exact.search(s.get("name", "").lower()) else 1)
            for s in stream_list:
                if not isinstance(s, dict):
                    continue
                sname = s.get("name", "").lower()
                dlo_name = s.get("dataLakeObjectInfo", {}).get("name", "") if isinstance(s.get("dataLakeObjectInfo"), dict) else ""
                if schema_name in sname or schema_lower in sname.replace("_", "") or schema_name in dlo_name:
                    cp["stream_name"] = s["name"]
                    dlo_info = s.get("dataLakeObjectInfo", {})
                    if isinstance(dlo_info, dict):
                        cp["dlo_name"] = dlo_info.get("name", "")
                    progress(q, "stream", f"Found existing stream: {cp['stream_name']} (DLO: {cp.get('dlo_name','')})", -1)
                    found = True
                    break
            if not found:
                # Schema is "in use" but no stream found — the old stream was deleted
                # but the schema registration persists. Try with a unique suffix.
                import hashlib as _hl
                suffix = _hl.md5(f"{schema_name}{time.time()}".encode()).hexdigest()[:8].upper()
                unique_schema = f"{schema_name[:SCHEMA_NAME_MAX - 9].rstrip('_')}_{suffix}"   # never longer than the cap
                progress(q, "stream", f"Retrying with unique schema name: {unique_schema}", -1)
                new_schema = {"name": unique_schema, "label": unique_schema,
                              "schemaType": "IngestApi", "fields": schema_fields}
                req.put(f"{sf_instance}/services/data/v62.0/ssot/connections/{connector_id}/schema",
                        headers=h, json={"schemas": [new_schema]})
                time.sleep(5)
                stream_payload["name"] = unique_schema
                stream_payload["label"] = unique_schema
                stream_payload["connectorInfo"]["connectorDetails"]["events"] = [unique_schema]
                stream_payload["dataLakeObjectInfo"]["label"] = unique_schema
                r_stream2 = req.post(f"{sf_instance}/services/data/v62.0/ssot/data-streams", headers=h, json=stream_payload)
                if r_stream2.status_code in (200, 201):
                    resp2 = r_stream2.json()
                    if isinstance(resp2, list): resp2 = resp2[0] if resp2 else {}
                    cp["stream_name"] = resp2.get("name", unique_schema)
                    cp.setdefault("all_stream_names", []).append(cp["stream_name"])
                    cp["dlo_name"] = resp2.get("dataLakeObjectInfo", {}).get("name", "")
                    cp["schema_name"] = unique_schema
                    progress(q, "stream", f"Created stream with new schema: {cp['stream_name']}", -1)
                else:
                    raise RuntimeError(f"Stream creation failed: {r_stream2.status_code} {r_stream2.text[:300]}")
        else:
            resp = r_stream.json()
            if isinstance(resp, list):
                resp = resp[0] if resp else {}
            cp["stream_name"] = resp.get("name", schema_name)
            cp.setdefault("all_stream_names", []).append(cp["stream_name"])
            dlo_info = resp.get("dataLakeObjectInfo", {})
            if isinstance(dlo_info, list):
                dlo_info = dlo_info[0] if dlo_info else {}
            cp["dlo_name"] = dlo_info.get("name", schema_name + "__dll")

        progress(q, "stream", "Waiting for DLO to become active...", 20)
        for attempt in range(30):
            time.sleep(10)
            r_poll = req.get(f"{sf_instance}/services/data/v62.0/ssot/data-streams/{cp['stream_name']}", headers=h)
            if r_poll.ok:
                status = r_poll.json().get("dataLakeObjectInfo", {}).get("status", "")
                if status == "ACTIVE":
                    break
            progress(q, "stream", f"Waiting for DLO... ({(attempt+1)*10}s)", 20)
        else:
            progress(q, "warn", "DLO did not reach ACTIVE in 5 min — continuing anyway", -1)

        time.sleep(30)
        cp["streams_done"] = True
        _save_cp(cp, slug, demo_dir)

    # --- Phase 3: Bulk Ingest ---
    if not cp.get("ingest_done"):
        progress(q, "ingest", "Ingesting data via Bulk API...", 25)
        sf_token, sf_instance = get_sf_token(config)
        dc_token, dc_domain = get_dc_token(sf_token, sf_instance)
        dch = dc_headers(dc_token)
        connector_name = sf.get("ingestion_connector_name", "analytics_builder_demo")
        schema_name = cp.get("schema_name", slug)

        # Rename columns to match sanitized schema field names (same function used for registration)
        col_rename = {col: clean_field_name(col) for col in df.columns}
        df_ingest = df.rename(columns=col_rename)

        job_payload = {
            "object": schema_name,
            "sourceName": connector_name,
            "operation": "upsert",
        }
        # A resumed build may still have its earlier job open or loading: let it finish (or abort
        # it if its upload never finished) before creating this run's job
        if cp.get("ingest_job_pending"):
            _clear_previous_ingest(dc_domain, dch, cp, schema_name, q)
        # Retries while the schema propagates (15-30s after DLO ACTIVE) and once on 409 Conflict
        job_id = _create_ingest_job(dc_domain, dch, job_payload, cp, q)
        # Saved now, not after the wait: if the build stops mid-load, the next run knows this job
        cp["ingest_job_pending"] = job_id
        cp["ingest_job_id"] = job_id
        cp.pop("ingest_state", None)
        _save_cp(cp, slug, demo_dir)

        cp["rows_sent"] = len(df_ingest)
        csv_buf = io.StringIO()
        df_ingest.to_csv(csv_buf, index=False)
        csv_bytes = csv_buf.getvalue().encode("utf-8")
        r_batch = req.put(f"https://{dc_domain}/api/v1/ingest/jobs/{job_id}/batches",
                          headers={"Authorization": f"Bearer {dc_token}", "Content-Type": "text/csv"},
                          data=csv_bytes)
        if not r_batch.ok:
            raise RuntimeError(f"Ingest upload failed: {r_batch.status_code} {r_batch.text[:300]}")
        r_close = req.patch(f"https://{dc_domain}/api/v1/ingest/jobs/{job_id}",
                            headers=dch, json={"state": "UploadComplete"})
        if not r_close.ok:
            raise RuntimeError(f"Ingest job could not be closed: {r_close.status_code} {r_close.text[:300]}")

        progress(q, "ingest", "Waiting for ingest to complete...", 30)
        state = ""
        for attempt in range(30):
            time.sleep(10)
            polled = _ingest_job_state(dc_domain, dch, job_id)
            if polled is None:
                # A failed status check (error response or dropped connection) isn't a failed job
                progress(q, "ingest", f"Status check failed, retrying... ({(attempt+1)*10}s)", 30)
                continue
            state = polled
            if state == "JobComplete":
                break
            elif state in ("Failed", "Aborted"):
                cp.pop("ingest_job_pending", None)
                _save_cp(cp, slug, demo_dir)
                raise RuntimeError(f"Ingest {state.lower()} (job {job_id})")
            progress(q, "ingest", f"Ingesting... {state} ({(attempt+1)*10}s)", 30)
        else:
            # Same as before: a slow ingest doesn't stop the build (the rows land when the job
            # finishes). It is now said out loud instead of passing silently.
            progress(q, "warn", f"Ingest still running after 5 min (last state: {state or 'unknown'}) — "
                                "continuing; data appears once the job completes", -1)

        cp["ingest_done"] = True
        cp["ingest_job_id"] = job_id
        cp["ingest_state"] = state            # "JobComplete", or the last state seen if it ran long
        cp.pop("ingest_job_pending", None)    # wait_for_ingest() follows a long job from here
        _save_cp(cp, slug, demo_dir)

    # --- Phase 3b: CRM Actionability (upsert Account records) ---
    outputs = build_config.get("outputs", {}) if build_config else {}
    if outputs.get("crm_actionable") and not cp.get("crm_done"):
        progress(q, "crm", "Creating CRM Account records...", 36)
        try:
            from crm_upserter import ensure_external_id_field, upsert_crm_records, demo_external_id
            sf_token, sf_instance = get_sf_token(config)

            ensure_external_id_field(sf_token, sf_instance, "Account", "Demo_External_ID__c")

            dims = story_config.get("dimensions", [])
            records = []
            # First row per entity, in one pass (was a full-frame filter per entity)
            for _, sample in df.drop_duplicates(subset="Entity ID").iterrows():
                eid = sample["Entity ID"]
                rec = {
                    "Name": f"{company} — {eid}",
                    # Scoped to this demo: bare E-0001 IDs are the same in every build, so a
                    # second demo in the org used to overwrite the first demo's Accounts
                    "Demo_External_ID__c": demo_external_id(slug, eid),
                }
                for d in dims:
                    if d in sample:
                        if d.lower() in ("region", "location", "geography"):
                            rec["BillingState"] = str(sample[d])
                        elif d.lower() in ("vertical", "industry", "sector"):
                            rec["Industry"] = str(sample[d])
                records.append(rec)

            result = upsert_crm_records(sf_token, sf_instance, "Account", "Demo_External_ID__c", records)
            cp["crm_account_ids"] = result
            cp["crm_ids_scoped"] = True          # these Accounts belong to this demo only (safe to delete with it)
            cp["crm_external_id_prefix"] = demo_external_id(slug, "")   # Account ext ID = prefix + Entity ID
            cp["crm_done"] = True   # only on success, so a resumed build retries a failed upsert
            _save_cp(cp, slug, demo_dir)
            progress(q, "crm", f"Created {len(records)} Account records", -1)
        except Exception as e:
            progress(q, "warn", f"CRM upsert failed (the build continues; it is retried on resume): {e}", -1)

    # --- Phase 4: Workspace + SDM + DO ---
    if not cp.get("sdm_done"):
        progress(q, "sdm", "Creating workspace and semantic model...", 35)
        sf_token, sf_instance = get_sf_token(config)
        h = sf_headers(sf_token)

        # Retry cleanup: delete prior workspace/SDM assets from failed runs
        if cp.get("all_dash_apis"):
            _cleanup_assets(cp["all_dash_apis"],
                f"{sf_instance}/services/data/v66.0/tableau/dashboards", h, "dashboard", q)
        if cp.get("all_viz_apis"):
            _cleanup_assets(cp["all_viz_apis"],
                f"{sf_instance}/services/data/v66.0/tableau/visualizations", h, "viz", q)
        if cp.get("all_sdm_apis"):
            _cleanup_assets(cp["all_sdm_apis"],
                f"{sf_instance}/services/data/v65.0/ssot/semantic/models", h, "SDM", q)
        if cp.get("all_ws_apis"):
            _cleanup_assets(cp["all_ws_apis"],
                f"{sf_instance}/services/data/v65.0/tableau/workspaces", h, "workspace", q)
        for k in ("ws_api", "sdm_api", "do_api", "dim_field_map", "measurement_map",
                   "display_date_api", "metric_apis", "viz_apis", "dash_api",
                   "viz_done", "dash_done", "metrics_done"):
            cp.pop(k, None)
        _save_cp(cp, slug, demo_dir)

        build_config = build_config or {}
        demo_label = build_config.get("demo_name", "") or company
        ws_label = f"{demo_label} Analytics"
        r_ws = req.post(f"{sf_instance}/services/data/v65.0/tableau/workspaces",
                        headers=h, json={"label": ws_label})
        r_ws.raise_for_status()
        cp["ws_api"] = r_ws.json().get("name", "")
        cp["all_ws_apis"].append(cp["ws_api"])

        sdm_label = f"{demo_label} Analytics"
        r_sdm = req.post(f"{sf_instance}/services/data/v65.0/ssot/semantic/models",
                         headers=h, json={"label": sdm_label, "dataspace": "default", "agentEnabled": True})
        r_sdm.raise_for_status()
        cp["sdm_api"] = r_sdm.json().get("apiName", "")
        cp["all_sdm_apis"].append(cp["sdm_api"])

        progress(q, "sdm", "Adding data object to semantic model...", 40)
        dlo_name = cp.get("dlo_name", slug + "__dll")
        demo_label = build_config.get("demo_name", "") or company
        r_do = req.post(f"{sf_instance}/services/data/v65.0/ssot/semantic/models/{cp['sdm_api']}/data-objects",
                        headers=h, json={
                            "dataLakeObjectName": dlo_name, "dataObjectName": dlo_name,
                            "label": f"{demo_label} Fact",
                            "dataObjectType": "dlo", "shouldIncludeAllFields": True,
                        })
        r_do.raise_for_status()
        cp["do_api"] = r_do.json().get("apiName", "")

        progress(q, "sdm", "Configuring measurements and dimensions...", 45)
        r_do_detail = req.get(
            f"{sf_instance}/services/data/v65.0/ssot/semantic/models/{cp['sdm_api']}/data-objects/{cp['do_api']}",
            headers=h)
        do_data = r_do_detail.json()

        dim_field_map = {}
        for dim in do_data.get("semanticDimensions", []):
            base_name = dim.get("dataObjectFieldName", "").replace("__c", "")
            dim_field_map[base_name] = dim["apiName"]

        measurement_map = {}
        for meas in do_data.get("semanticMeasurements", []):
            base_name = meas.get("dataObjectFieldName", "").replace("__c", "")
            measurement_map[base_name] = meas["apiName"]

        cp["dim_field_map"] = dim_field_map
        cp["measurement_map"] = measurement_map

        for mc in metric_config:
            meas_api = _find_measurement(mc, measurement_map)
            if meas_api:
                agg = mc.get("agg", "Average")
                req.put(
                    f"{sf_instance}/services/data/v65.0/ssot/semantic/models/{cp['sdm_api']}/data-objects/{cp['do_api']}/measurements/{meas_api}",
                    headers=h, json={
                        "apiName": meas_api,
                        "label": mc["label"],
                        "dataObjectFieldName": meas_api.rstrip("0123456789") + "__c" if "__c" not in meas_api else meas_api,
                        "aggregationType": agg,
                        "description": mc.get("description", ""),
                    })

        # PUT descriptions on dimensions so Concierge understands what each field means
        dim_descriptions = story_config.get("dim_descriptions", {})
        for dim in do_data.get("semanticDimensions", []):
            dim_api = dim["apiName"]
            base = dim.get("dataObjectFieldName", "").replace("__c", "")
            label = dim.get("label", base)
            desc = dim_descriptions.get(base, dim_descriptions.get(label, ""))
            if not desc:
                desc = f"Use this field to filter or group by {label}."
            try:
                req.put(
                    f"{sf_instance}/services/data/v65.0/ssot/semantic/models/{cp['sdm_api']}/data-objects/{cp['do_api']}/dimensions/{dim_api}",
                    headers=h, json={
                        "apiName": dim_api,
                        "label": label,
                        "dataObjectFieldName": dim.get("dataObjectFieldName", ""),
                        "description": desc,
                    })
            except Exception:
                pass

        progress(q, "sdm", "Creating self-healing Display Date...", 50)
        build_date_str = TODAY.strftime("%Y-%m-%d")
        date_field_api = dim_field_map.get("date") or dim_field_map.get("Date", "")
        if not date_field_api:
            all_dim_keys = list(dim_field_map.keys())
            progress(q, "warn", f"No 'date' dimension found in field map. Keys: {all_dim_keys[:10]}", -1)
            for k, v in dim_field_map.items():
                if "date" in k.lower():
                    date_field_api = v
                    progress(q, "info", f"Using '{k}' → '{v}' as date dimension", -1)
                    break

        expression = f'DATEADD("day", DATEDIFF("day", #{build_date_str}#, [{cp["do_api"]}].[{date_field_api}]), TODAY())'
        progress(q, "info", f"Display Date expression: {expression}", -1)
        r_dd = req.post(
            f"{sf_instance}/services/data/v65.0/ssot/semantic/models/{cp['sdm_api']}/calculated-dimensions",
            headers=h, json={
                "apiName": "Display_Date", "label": "Display Date",
                "expression": expression, "dataType": "Date",
            })
        if r_dd.ok:
            cp["display_date_api"] = r_dd.json().get("apiName", "Display_Date")
            progress(q, "info", f"Display Date created: {cp['display_date_api']}", -1)
        else:
            cp["display_date_api"] = ""
            progress(q, "warn", f"Display Date creation failed: {r_dd.text[:300]}", -1)

        cp["build_date"] = build_date_str
        cp["sdm_done"] = True
        _save_cp(cp, slug, demo_dir)

    # --- Phase 5: Metrics ---
    if not cp.get("metrics_done"):
        progress(q, "metrics", "Creating semantic metrics...", 55)
        sf_token, sf_instance = get_sf_token(config)
        h = sf_headers(sf_token)

        cp["metric_apis"] = []
        mmap = cp.get("measurement_map", {})
        for i, mc in enumerate(metric_config):
            if mc.get("no_metric"):
                continue   # a helper column (e.g. a data app's site coordinates), not a business metric
            pct = 55 + int(10 * (i / len(metric_config)))
            progress(q, "metrics", f"Creating metric {i+1}/{len(metric_config)}: {mc['label']}...", pct)

            # Match measurement using robust fuzzy matcher
            meas_api = _find_measurement(mc, mmap)
            if not meas_api:
                progress(q, "warn", f"No measurement found for {mc['label']} (field={mc['field']}, keys={list(mmap.keys())[:8]})", -1)
                continue

            clc_base = clean_field_name(mc['field'])
            clc_api = f"{clc_base}_clc"
            is_rate = is_percent_metric(mc)
            clc_expression = f'AVG([{cp["do_api"]}].[{meas_api}])'
            if mc.get("agg") == "Sum":
                clc_expression = f'SUM([{cp["do_api"]}].[{meas_api}])'

            r_clc = req.post(
                f"{sf_instance}/services/data/v65.0/ssot/semantic/models/{cp['sdm_api']}/calculated-measurements",
                headers=h, json={
                    "apiName": clc_api, "label": mc["label"],
                    "aggregationType": "UserAgg", "dataType": "Percentage" if is_rate else "Number",
                    "decimalPlace": 1 if is_rate else 2, "directionality": "Up" if mc.get("sentiment") == "up_is_good" else "Down",
                    "displayCategory": "Continuous", "expression": clc_expression,
                    "filters": [], "isOverrideBase": False, "isVisible": True,
                    "level": "AggregateFunction", "overriddenProperties": [],
                    "semanticDataType": "None",
                })
            if not r_clc.ok:
                progress(q, "warn", f"CLC {mc['label']} failed: {r_clc.text[:200]}", -1)
                continue

            mtc_api = f"{clc_base}_mtc"
            dd_api = cp.get("display_date_api", "")
            if dd_api:
                time_ref = {"calculatedFieldApiName": dd_api}
            else:
                raw_date_api = cp.get("dim_field_map", {}).get("date", "")
                time_ref = {"tableFieldReference": {"fieldApiName": raw_date_api, "tableApiName": cp["do_api"]}}
                progress(q, "warn", f"No Display Date — metric '{mc['label']}' using raw date field '{raw_date_api}'", -1)

            _skip = SYSTEM_DIM_BASES | {"date", "record_id", "entity_id", "day_offset", "record id", "entity id"}
            dim_refs = [{"tableFieldReference": {"fieldApiName": dapi, "tableApiName": cp["do_api"]}}
                        for dname, dapi in cp.get("dim_field_map", {}).items()
                        if dname.lower().replace(" ", "_") not in _skip]

            r_mtc = req.post(
                f"{sf_instance}/services/data/v66.0/ssot/semantic/models/{cp['sdm_api']}/metrics?minorVersion=12",
                headers=h, json={
                    "apiName": mtc_api, "label": mc["label"],
                    "measurementReference": {"calculatedFieldApiName": clc_api},
                    "timeDimensionReference": time_ref,
                    "timeGrains": ["Month", "Quarter", "Year"],
                    "aggregationType": "UserAgg",
                    "additionalDimensions": dim_refs,
                    "insightsSettings": {
                        "insightsDimensionsReferences": dim_refs,
                        "sentiment": SENTIMENT_MAP.get(mc.get("sentiment", ""), "SentimentTypeUpIsGood"),
                        "singularNoun": mc.get("singular", mc["label"].lower()),
                        "pluralNoun": mc.get("plural", mc["label"].lower() + "s"),
                    },
                })
            if r_mtc.ok:
                cp["metric_apis"].append(r_mtc.json().get("apiName", mtc_api))
            else:
                progress(q, "warn", f"Metric {mc['label']} failed: {r_mtc.text[:200]}", -1)

        cp["metrics_done"] = True
        _save_cp(cp, slug, demo_dir)

    # --- Phase 5b: SDM Enhancement (MCP) — field descriptions, sentiment, business preferences ---
    if not cp.get("sdm_enhanced") and cp.get("sdm_done"):
        progress(q, "sdm", "Enhancing SDM for Concierge (descriptions, sentiment, preferences)...", 66)
        mcp_ok = False
        try:
            from mcp_client import MCPClient
            mcp = MCPClient(config)
            if mcp.available:
                mcp.authenticate()
                mcp.initialize()
                mcp_ok = True
        except Exception as e:
            progress(q, "warn", f"MCP not available, skipping SDM enhancement: {str(e)[:150]}", -1)

        if mcp_ok:
            sdm_api = cp["sdm_api"]
            do_api = cp["do_api"]

            # --- Measurement updates: label, description, aggregation, sentiment ---
            mmap = cp.get("measurement_map", {})
            for mc in metric_config:
                meas_api = _find_measurement(mc, mmap)
                if not meas_api:
                    continue

                # Build the dataObjectFieldName from the measurement_map key
                for mk, mv in mmap.items():
                    if mv == meas_api:
                        do_field = mk + "__c"
                        break
                else:
                    do_field = meas_api.rstrip("0123456789") + "__c"

                sentiment = SENTIMENT_MAP.get(mc.get("sentiment", ""), "SentimentTypeUpIsGood")
                try:
                    mcp.update_measure(sdm_api, do_api, meas_api,
                        dataObjectFieldName=do_field, isVisible=True,
                        label=mc["label"], description=mc.get("description", ""),
                        aggregationType=mc.get("agg", "Average"), sentiment=sentiment)
                    progress(q, "info", f"  Measure updated: {mc['label']}", -1)
                except Exception as e:
                    progress(q, "warn", f"  Measure update failed ({mc['label']}): {str(e)[:150]}", -1)

            # Hide day_offset measurement
            day_api = mmap.get("day_offset")
            if day_api:
                try:
                    mcp.update_measure(sdm_api, do_api, day_api,
                        dataObjectFieldName="day_offset__c", isVisible=False)
                except Exception:
                    pass

            # --- Dimension updates: label, description, hide system fields ---
            dim_map = cp.get("dim_field_map", {})
            dim_descs = story_config.get("dim_descriptions", {})
            dim_vals = story_config.get("dimension_values", {})
            user_dims = story_config.get("dimensions", [])

            for base_name, dim_api in dim_map.items():
                is_system = base_name.lower().replace(" ", "_") in SYSTEM_DIM_BASES
                do_field = base_name + "__c" if not base_name.endswith("__c") else base_name
                # Fix DC system fields that don't follow the __c pattern
                if base_name == "DataSource":
                    do_field = "DataSource__c"
                elif base_name == "DataSourceObject":
                    do_field = "DataSourceObject__c"

                if is_system:
                    try:
                        mcp.update_dimension(sdm_api, do_api, dim_api,
                            dataObjectFieldName=do_field, isVisible=False)
                    except Exception:
                        pass
                    continue

                # Human-friendly label
                label = base_name.replace("_", " ").title()
                for ud in user_dims:
                    if ud.lower().replace(" ", "_") == base_name.lower().replace(" ", "_"):
                        label = ud
                        break

                # Description from story config or auto-generate with values
                desc = dim_descs.get(base_name, dim_descs.get(label, ""))
                if not desc:
                    vals = dim_vals.get(label, dim_vals.get(base_name, []))
                    if vals:
                        desc = f"Filter or group by {label}. Values: {', '.join(vals[:8])}."
                    else:
                        desc = f"Use to filter or group by {label}."

                try:
                    mcp.update_dimension(sdm_api, do_api, dim_api,
                        dataObjectFieldName=do_field, isVisible=True,
                        label=label, description=desc)
                    progress(q, "info", f"  Dimension updated: {label}", -1)
                except Exception as e:
                    progress(q, "warn", f"  Dimension update failed ({label}): {str(e)[:150]}", -1)

            # --- Calculated Measurement descriptions ---
            progress(q, "sdm", "Setting calc field and metric descriptions...", 68)
            try:
                sdm_full = mcp.get_semantic_model(
                    modelApiNameOrId=sdm_api, includeModelContent=True)
                _content = sdm_full if isinstance(sdm_full, list) else sdm_full.get("content", []) if isinstance(sdm_full, dict) else []
                sdm_text = _content[0].get("text", "{}") if _content else "{}"
                sdm_data = json.loads(sdm_text) if isinstance(sdm_text, str) else sdm_text
            except Exception:
                sdm_data = {}

            mc_by_field = {mc["field"]: mc for mc in metric_config}
            for cm in sdm_data.get("semanticCalculatedMeasurements", []):
                base_key = cm["apiName"].replace("_clc", "")
                mc = mc_by_field.get(base_key, {})
                desc = mc.get("description", "")
                why = mc.get("why_it_matters", "")
                if not desc:
                    continue
                is_rate = is_percent_metric(mc)
                body = {
                    "apiName": cm["apiName"], "label": cm.get("label", ""),
                    "expression": cm.get("expression", ""),
                    "dataType": "Percentage" if is_rate else cm.get("dataType", "Number"),
                    "aggregationType": cm.get("aggregationType", "UserAgg"),
                    "displayCategory": cm.get("displayCategory", "Continuous"),
                    "decimalPlace": 1 if is_rate else cm.get("decimalPlace", 4),
                    "directionality": cm.get("directionality", "Up"),
                    "isVisible": cm.get("isVisible", True),
                    "isOverrideBase": cm.get("isOverrideBase", False),
                    "semanticDataType": cm.get("semanticDataType", "None"),
                    "filters": cm.get("filters", []),
                    "description": desc,
                }
                try:
                    mcp.update_calculated_measure(sdm_api, cm["apiName"], body)
                    progress(q, "info", f"  Calc measure desc: {cm.get('label', cm['apiName'])}", -1)
                except Exception as e:
                    progress(q, "warn", f"  Calc measure desc failed ({cm['apiName']}): {str(e)[:120]}", -1)

            # --- Calculated Dimension descriptions ---
            for cd in sdm_data.get("semanticCalculatedDimensions", []):
                desc = "Self-healing date anchored to today." if "date" in cd["apiName"].lower() else ""
                if not desc:
                    continue
                body = {
                    "apiName": cd["apiName"], "label": cd.get("label", ""),
                    "expression": cd.get("expression", ""),
                    "dataType": cd.get("dataType", "Date"),
                    "displayCategory": cd.get("displayCategory", "Discrete"),
                    "isVisible": cd.get("isVisible", True),
                    "isOverrideBase": cd.get("isOverrideBase", False),
                    "description": desc,
                }
                try:
                    mcp.update_calculated_dimension(sdm_api, cd["apiName"], body)
                    progress(q, "info", f"  Calc dim desc: {cd.get('label', cd['apiName'])}", -1)
                except Exception as e:
                    progress(q, "warn", f"  Calc dim desc failed ({cd['apiName']}): {str(e)[:120]}", -1)

            # --- Metric descriptions (full PUT — must preserve insightsSettings) ---
            for m in sdm_data.get("semanticMetrics", []):
                base_key = m["apiName"].replace("_mtc", "")
                mc = mc_by_field.get(base_key, {})
                desc = mc.get("description", "")
                why = mc.get("why_it_matters", "")
                full_desc = f"{desc} {why}".strip() if desc else ""
                if not full_desc:
                    continue
                try:
                    mcp.update_metric(sdm_api, m["apiName"],
                        label=m.get("label", ""),
                        description=full_desc,
                        measurementReference=m.get("measurementReference", {}),
                        timeDimensionReference=m.get("timeDimensionReference", {}),
                        aggregationType=m.get("aggregationType", "UserAgg"),
                        timeGrains=m.get("timeGrains", ["Month", "Quarter", "Year"]),
                        additionalDimensions=m.get("additionalDimensions", []),
                        insightsSettings=m.get("insightsSettings", {}))
                    progress(q, "info", f"  Metric desc: {m.get('label', m['apiName'])}", -1)
                except Exception as e:
                    progress(q, "warn", f"  Metric desc failed ({m['apiName']}): {str(e)[:120]}", -1)

            # --- Business Preferences ---
            bp_text = generate_business_preferences(
                company, story_config, metric_config,
                story_config.get("dimension_values", {}))
            try:
                mcp.update_business_preferences(sdm_api, bp_text)
                cp["business_preferences"] = bp_text
                progress(q, "info", f"  Business preferences set ({len(bp_text)} chars)", -1)
            except Exception as e:
                progress(q, "warn", f"  Business preferences failed: {str(e)[:200]}", -1)
                cp["business_preferences"] = bp_text

        cp["sdm_enhanced"] = True
        _save_cp(cp, slug, demo_dir)

    # Dashboard templates picked in the UI. "dynamic" is the story-driven composer
    # (compose_dashboard_runner) — built after (or instead of) a layout template.
    dash_templates = (build_config or {}).get("dashboard_templates") or \
        [(build_config or {}).get("dashboard_template", "z_layout")]
    want_dynamic = "dynamic" in dash_templates
    layout_template = next((t for t in dash_templates if t != "dynamic"), None)

    # Data only (a data app's generated data): the SDM and metrics, no vizzes or dashboard
    if (build_config or {}).get("data_only") and not cp.get("viz_done"):
        cp["viz_done"] = cp["dash_done"] = True
        _save_cp(cp, slug, demo_dir)

    if want_dynamic and not layout_template and not cp.get("viz_done"):
        # Dynamic only: clear tracked prior assets, then skip the template phase
        sf_token, sf_instance = get_sf_token(config)
        h = sf_headers(sf_token)
        if cp.get("all_dash_apis"):
            _cleanup_assets(cp["all_dash_apis"],
                f"{sf_instance}/services/data/v66.0/tableau/dashboards", h, "dashboard", q)
        if cp.get("all_viz_apis"):
            _cleanup_assets(cp["all_viz_apis"],
                f"{sf_instance}/services/data/v66.0/tableau/visualizations", h, "viz", q)
        for k in ("viz_apis", "dash_api", "composed_done", "composed_viz_apis", "composed_dash_api"):
            cp.pop(k, None)
        cp["viz_done"] = cp["dash_done"] = True
        _save_cp(cp, slug, demo_dir)

    # --- Phase 6: Visualizations + Dashboard ---
    if not cp.get("viz_done"):
        progress(q, "viz", "Creating visualizations...", 70)
        sf_token, sf_instance = get_sf_token(config)
        h = sf_headers(sf_token)

        # Retry cleanup: delete prior viz/dashboard assets from failed runs
        if cp.get("all_dash_apis"):
            _cleanup_assets(cp["all_dash_apis"],
                f"{sf_instance}/services/data/v66.0/tableau/dashboards", h, "dashboard", q)
        if cp.get("all_viz_apis"):
            _cleanup_assets(cp["all_viz_apis"],
                f"{sf_instance}/services/data/v66.0/tableau/visualizations", h, "viz", q)
        for k in ("viz_apis", "dash_api", "dash_done", "composed_done", "composed_viz_apis", "composed_dash_api",
                  "template_warning"):
            cp.pop(k, None)
        _save_cp(cp, slug, demo_dir)

        # --- Primary path: Package & Deploy templates (pixel-perfect, 72-col grid) ---
        template_deployed = False
        try:
            from template_deployer import deploy_template, AVAILABLE_TEMPLATES
            template_name = layout_template or "z_layout"
            if template_name in AVAILABLE_TEMPLATES:
                progress(q, "viz", f"Deploying {template_name.replace('_', ' ').title()} template...", 72)

                # Get workspace ID and SDM info
                r_ws = req.get(f"{sf_instance}/services/data/v65.0/tableau/workspaces/{cp['ws_api']}", headers=h)
                ws_info = r_ws.json() if r_ws.ok else {}
                ws_id = ws_info.get("id", "")
                ws_label = ws_info.get("label", cp["ws_api"])

                r_sdm = req.get(f"{sf_instance}/services/data/v65.0/ssot/semantic/models/{cp['sdm_api']}", headers=h)
                sdm_info = r_sdm.json() if r_sdm.ok else {}
                sdm_label = sdm_info.get("label", cp["sdm_api"])
                sdm_id = sdm_info.get("id", "")

                # Build field_map: template uses D16 field names, remap to target SDM
                # The template vizzes reference _clc calc measures and DO dimensions
                # Only use CLCs that were actually created (metric creation may have partially failed)
                created_metric_bases = [m.replace("_mtc", "") for m in cp.get("metric_apis", [])]
                clc_apis = [f"{base}_clc" for base in created_metric_bases]
                dim_map = cp.get("dim_field_map", {})
                SYSTEM_DIMS = {"date", "record_id", "entity_id", "day_offset", "kq_record_id",
                               "datasourceobject", "datasource", "cdp_sys_sourceversion",
                               "data_source_object", "data_source"}
                user_dims = [(k, v) for k, v in dim_map.items()
                             if k.lower().replace(" ", "_") not in SYSTEM_DIMS]
                # Story order: the culprit dimension must color the trend line
                user_dims = [(k, dim_map[k]) for k in story_ordered([k for k, _ in user_dims], story_config)]

                # Metrics actually created, in METRIC_CONFIG order
                mc_by_base = {clean_field_name(mc["field"]): mc for mc in metric_config}
                created_mcs = [mc_by_base[b] for b in created_metric_bases if b in mc_by_base]
                # Breakdown charts show the first supporting metric that was created
                detail_mc = created_mcs[1] if len(created_mcs) > 1 else (created_mcs[0] if created_mcs else None)

                # Map template fields to this demo's fields
                field_map = {}
                # Display Date calc dim
                display_date_api = cp.get("display_date_api", "Display_Date")
                if display_date_api and display_date_api != "Display_Date":
                    field_map["Display_Date"] = display_date_api
                # Primary measure for hero trend line
                if clc_apis:
                    field_map["platform_utilization_rate_clc"] = clc_apis[0]
                # Breakdown measure for detail vizzes
                if len(clc_apis) > 1:
                    field_map["reports_migrated_to_tableau_clc"] = clc_apis[1]
                # Dimensions for grouping/breakdown/detail
                dim_template_names = ["team1", "report_type1", "system_source1", "request_status1"]
                for i, tmpl_dim in enumerate(dim_template_names):
                    if i < len(user_dims):
                        field_map[tmpl_dim] = user_dims[i][1]  # map to target dim apiName

                # Display labels: the story's own dimension names ("Employer Partner")
                story_dim_labels = {clean_field_name(d): d for d in story_config.get("dimensions", [])}
                dim_labels = [story_dim_labels.get(ud[0], ud[0].replace("_", " ").title()) for ud in user_dims]

                # Filter fields
                filter_fields = [
                    {"fieldName": api, "objectName": cp["do_api"], "label": dim_labels[i]}
                    for i, (name, api) in enumerate(user_dims[:6])
                ]

                # Build label_map: remap D16 display labels → this demo's labels
                label_map = {}
                # Map D16 metric labels to this demo's metric labels
                d16_metric_labels = [
                    "Tableau Platform Utilization Rate",
                    "Reports Migrated to Tableau",
                    "Report Fulfillment Cycle Time",
                    "SF Native Report Usage",
                ]
                d16_dim_labels = ["Team", "Report Type", "System Source", "Request Status"]
                for i, d16_label in enumerate(d16_metric_labels):
                    if i < len(created_mcs):
                        label_map[d16_label] = created_mcs[i]["label"]
                for i, d16_label in enumerate(d16_dim_labels):
                    if i < len(dim_labels):
                        label_map[d16_label] = dim_labels[i]

                # Viz title labels — replace generic template labels with meaningful ones
                primary_label = created_mcs[0]["label"] if created_mcs else "Metric"
                detail_label = detail_mc["label"] if detail_mc else primary_label
                label_map["Trend Line"] = f"{primary_label} Over Time"
                label_map["Donut Chart"] = f"{detail_label} by {dim_labels[2]}" if len(dim_labels) > 2 else detail_label
                # A donut is share of a whole — only a summed metric has one
                donut_as_bar = not detail_mc or detail_mc.get("agg") != "Sum"
                percent_fields = [f"{clean_field_name(mc['field'])}_clc" for mc in created_mcs
                                  if is_percent_metric(mc)]
                label_map["Horizontal Bar"] = f"{detail_label} by {dim_labels[1]}" if len(dim_labels) > 1 else detail_label
                label_map["Detail Bar 2"] = f"{detail_label} by {dim_labels[0]}" if dim_labels else detail_label
                label_map["Details Table"] = "Details"

                # Detail chart section headers for text_6, text_7, text_8
                detail_headers = []
                # text_6 → Donut header (dim[2])
                detail_headers.append(f"{detail_label} by {dim_labels[2]}" if len(dim_labels) > 2 else detail_label)
                # text_7 → Horizontal Bar header (dim[1])
                detail_headers.append(f"{detail_label} by {dim_labels[1]}" if len(dim_labels) > 1 else detail_label)
                # text_8 → Detail Bar 2 header (dim[0])
                detail_headers.append(f"{detail_label} by {dim_labels[0]}" if dim_labels else detail_label)

                demo_label = build_config.get("demo_name", "") or company if build_config else company
                results = deploy_template(
                    template_name=template_name,
                    sf_token=sf_token,
                    sf_instance=sf_instance,
                    sdm_api=cp["sdm_api"],
                    sdm_label=sdm_label,
                    sdm_id=sdm_id,
                    ws_api=cp["ws_api"],
                    ws_label=ws_label,
                    ws_id=ws_id,
                    do_api=cp.get("do_api", ""),
                    slug=slug,
                    dash_label=f"{demo_label} Dashboard",
                    metric_apis=[m for m in cp.get("metric_apis", [])],
                    filter_fields=filter_fields,
                    title_text=demo_label,
                    detail_header="Details",
                    field_map=field_map if field_map else None,
                    label_map=label_map if label_map else None,
                    detail_headers=detail_headers,
                    percent_fields=percent_fields,
                    donut_as_bar=donut_as_bar,
                    # Details table: the first metrics as columns (it shipped dimensions only)
                    table_measures=[{"fieldName": f"{clean_field_name(mc['field'])}_clc", "label": mc["label"],
                                     "percent": is_percent_metric(mc)} for mc in created_mcs[:3]],
                    # Templates captured from customer demos are remapped by role (template_deployer)
                    role_target={
                        "measures": [{"field": f"{clean_field_name(mc['field'])}_clc", "label": mc["label"],
                                      "percent": is_percent_metric(mc), "sum": mc.get("agg") == "Sum"}
                                     for mc in created_mcs],
                        "dims": [{"field": api, "label": dim_labels[i]} for i, (_, api) in enumerate(user_dims)],
                        "date": display_date_api or "Display_Date",
                        "metrics": list(cp.get("metric_apis", [])),
                        "title": demo_label,
                    },
                )

                if results.get("dashboard") and not results.get("errors"):
                    cp["viz_apis"] = [v["name"] for v in results["vizzes_created"].values()]
                    cp["all_viz_apis"].extend(cp["viz_apis"])
                    cp["dash_api"] = results["dashboard"]["name"]
                    cp["all_dash_apis"].append(cp["dash_api"])
                    cp["viz_done"] = True
                    cp["dash_done"] = True
                    template_deployed = True
                    progress(q, "dash", f"Template dashboard deployed: {cp['dash_api']} ({len(cp['viz_apis'])} vizzes)", 85)
                    _save_cp(cp, slug, demo_dir)
                elif results.get("vizzes_created"):
                    # Vizzes created but dashboard failed
                    cp["viz_apis"] = [v["name"] for v in results["vizzes_created"].values()]
                    cp["all_viz_apis"].extend(cp["viz_apis"])
                    cp["viz_done"] = True
                    _save_cp(cp, slug, demo_dir)
                    _template_failed(cp, template_name, results["errors"], q)
                else:
                    _template_failed(cp, template_name, results.get("errors") or ["unknown error"], q)
        except Exception as e:
            _template_failed(cp, layout_template or "z_layout", [str(e)], q)

        # --- Fallback: MCP path (only if template deploy didn't succeed) ---
        mcp_available = False
        if not template_deployed and not cp.get("viz_done"):
            try:
                from mcp_client import MCPClient
                mcp = MCPClient(config)
                if mcp.available:
                    mcp.authenticate()
                mcp.initialize()
                mcp_available = True
                progress(q, "viz", "MCP connected — using premium dashboard builder", -1)
            except Exception as e:
                progress(q, "info", f"MCP not available ({e}) — using REST fallback", -1)

        def _parse_mcp_result(result):
            """Extract the actual data from an MCP tool response.
            MCP wraps in {"content": [{"text": "<json>"}]}.
            Viz creation returns {"defaultExc": "<nested-json>", "responseCode": 201}."""
            if not isinstance(result, dict):
                return {}
            if result.get("isError"):
                err_text = result.get("content", [{}])[0].get("text", "Unknown error") if result.get("content") else "Unknown error"
                raise RuntimeError(f"MCP error: {err_text[:200]}")
            content = result.get("content", [])
            if content and content[0].get("type") == "text":
                try:
                    outer = json.loads(content[0]["text"])
                except (json.JSONDecodeError, KeyError):
                    return result
                if isinstance(outer, list):
                    return outer[0] if outer else {}
                # Handle double-nested: {"defaultExc": "<json>", "responseCode": 201}
                if isinstance(outer, dict) and "defaultExc" in outer:
                    try:
                        return json.loads(outer["defaultExc"])
                    except (json.JSONDecodeError, KeyError):
                        pass
                return outer
            return result

        if mcp_available:
            # --- MCP path: slim viz specs (fields + chart type) + dashboard ---
            try:
                cp["viz_apis"] = []
                SYSTEM_DIMS = {"date", "record_id", "entity_id", "day_offset", "kq_record_id",
                               "datasourceobject", "datasource", "cdp_sys_sourceversion",
                               "data_source_object", "data_source"}
                user_dim_names = story_ordered([k for k in cp.get("dim_field_map", {}).keys()
                                                if k.lower().replace(" ", "_") not in SYSTEM_DIMS], story_config)
                do_api = cp["do_api"]
                # MCP vizzes use the raw date field (not Display_Date calc dim)
                # because calc dims are model-level and can't have objectName
                date_field_api = cp.get("dim_field_map", {}).get("date", "")
                meas_map = cp.get("measurement_map", {})

                # Get workspace ID and SDM label (MCP needs these exact params)
                r_ws_info = req.get(f"{sf_instance}/services/data/v65.0/tableau/workspaces/{cp['ws_api']}", headers=h)
                ws_id = r_ws_info.json().get("id", "") if r_ws_info.ok else ""
                r_sdm_info = req.get(f"{sf_instance}/services/data/v65.0/ssot/semantic/models/{cp['sdm_api']}", headers=h)
                sdm_label = r_sdm_info.json().get("label", "") if r_sdm_info.ok else ""

                # Build viz plan: alternate between trend line and bar chart
                viz_plan = []
                for i, mc in enumerate(metric_config[:4]):
                    meas_api = _find_measurement(mc, meas_map)
                    if not meas_api:
                        continue
                    dim = user_dim_names[i % len(user_dim_names)] if user_dim_names else None
                    dim_api = cp.get("dim_field_map", {}).get(dim, "") if dim else ""
                    func = "Avg" if mc.get("agg", "Average") == "Average" else "Sum"
                    fmt = "Percent" if is_percent_metric(mc) else "Number"

                    if i == 0:
                        # First viz: trend line over time
                        viz_plan.append({
                            "label": f"{mc['label']} Over Time",
                            "name": f"{slug}_{mc['field']}_trend",
                            "fields": {
                                "F1": {"objectName": do_api, "fieldName": date_field_api,
                                        "displayCategory": "Discrete", "function": "DateTruncMonth"},
                                "F2": {"objectName": do_api, "fieldName": meas_api,
                                        "displayCategory": "Continuous", "function": func,
                                        "numberFormat": fmt},
                            },
                            "spec": {"layout": "Vizql", "columns": ["F1"], "rows": ["F2"],
                                     "marks": {"panes": {"type": "Line"}}},
                        })
                    elif i == 1 and dim_api:
                        # Second viz: bar by dimension
                        viz_plan.append({
                            "label": f"{mc['label']} by {dim}",
                            "name": f"{slug}_{mc['field']}_bar",
                            "fields": {
                                "F1": {"objectName": do_api, "fieldName": dim_api,
                                        "displayCategory": "Discrete"},
                                "F2": {"objectName": do_api, "fieldName": meas_api,
                                        "displayCategory": "Continuous", "function": func,
                                        "numberFormat": fmt},
                            },
                            "spec": {"layout": "Vizql", "columns": ["F1"], "rows": ["F2"],
                                     "marks": {"panes": {"type": "Bar"}}},
                            "sortIntent": "MeasureDescending",
                        })
                    elif dim_api:
                        # Multi-line by dimension
                        viz_plan.append({
                            "label": f"{mc['label']} by {dim}",
                            "name": f"{slug}_{mc['field']}_multi",
                            "fields": {
                                "F1": {"objectName": do_api, "fieldName": date_field_api,
                                        "displayCategory": "Discrete", "function": "DateTruncMonth"},
                                "F2": {"objectName": do_api, "fieldName": meas_api,
                                        "displayCategory": "Continuous", "function": func,
                                        "numberFormat": fmt},
                                "F3": {"objectName": do_api, "fieldName": dim_api,
                                        "displayCategory": "Discrete"},
                            },
                            "spec": {"layout": "Vizql", "columns": ["F1", "F3"], "rows": ["F2"],
                                     "marks": {"panes": {"type": "Line",
                                               "encodings": [{"fieldKey": "F3", "type": "Color"}]}}},
                        })
                    else:
                        # Fallback: simple trend
                        viz_plan.append({
                            "label": f"{mc['label']} Trend",
                            "name": f"{slug}_{mc['field']}_trend",
                            "fields": {
                                "F1": {"objectName": do_api, "fieldName": date_field_api,
                                        "displayCategory": "Discrete", "function": "DateTruncMonth"},
                                "F2": {"objectName": do_api, "fieldName": meas_api,
                                        "displayCategory": "Continuous", "function": func,
                                        "numberFormat": fmt},
                            },
                            "spec": {"layout": "Vizql", "columns": ["F1"], "rows": ["F2"],
                                     "marks": {"panes": {"type": "Line"}}},
                        })

                for i, vp in enumerate(viz_plan):
                    progress(q, "viz", f"Creating viz {i+1}/{len(viz_plan)} via MCP: {vp['label']}...", 70 + int(5 * i))
                    try:
                        raw = mcp.create_visualization(
                            label=vp["label"],
                            workspaceId=ws_id,
                            workspaceName=cp["ws_api"],
                            semanticModelName=cp["sdm_api"],
                            semanticModelLabel=sdm_label,
                            fields=vp["fields"],
                            visualSpecification=vp["spec"],
                            sortIntent=vp.get("sortIntent", "None"),
                        )
                        parsed = _parse_mcp_result(raw)
                        viz_api = parsed.get("name", "")
                        if viz_api:
                            cp["viz_apis"].append(viz_api)
                            cp["all_viz_apis"].append(viz_api)
                            progress(q, "viz", f"Created viz: {vp['label']} → {viz_api}", -1)
                        else:
                            progress(q, "warn", f"MCP viz {vp['label']}: no name in response: {str(parsed)[:150]}", -1)
                    except Exception as e:
                        progress(q, "warn", f"MCP viz {vp['label']} failed: {e}", -1)

                _save_cp(cp, slug, demo_dir)

                # MCP vizzes done — now create dashboard via MCP with upsert + place pattern
                if cp["viz_apis"]:
                    cp["viz_done"] = True
                    progress(q, "viz", f"Created {len(cp['viz_apis'])} vizzes via MCP", -1)
                    _save_cp(cp, slug, demo_dir)

                    progress(q, "dash", "Creating dashboard via MCP...", 80)
                    try:
                        demo_label = build_config.get("demo_name", "") or company
                        raw = mcp.create_dashboard(
                            name=f"{slug}_dashboard",
                            label=f"{demo_label} Dashboard",
                            workspaceIdOrApiName=cp["ws_api"],
                            minorVersion=-1,
                        )
                        parsed = _parse_mcp_result(raw)
                        dash_api = parsed.get("name", "")
                        if dash_api:
                            cp["dash_api"] = dash_api
                            cp["all_dash_apis"].append(dash_api)

                            # Build operations: upsert widgets + place on page
                            ops = []

                            # Metric widgets across top
                            for mi, mtc in enumerate(cp.get("metric_apis", [])[:3]):
                                wn = f"kpi_{mi}"
                                ops.append({"operation": "upsert_metric_widget",
                                    "widget": {"type": "metric", "name": wn,
                                        "source": {"name": mtc},
                                        "parameters": {"metricOption": {"sdmApiName": cp["sdm_api"]}}}})
                                ops.append({"operation": "place_widget_on_page",
                                    "pageName": "page_1",
                                    "placement": {"name": wn, "row": 0, "column": mi * 16, "rowspan": 6, "colspan": 16}})

                            # Filter widgets
                            for fi, (dname, dapi) in enumerate(
                                [(k, v) for k, v in cp.get("dim_field_map", {}).items()
                                 if k.lower() not in ("date", "record_id", "entity_id", "day_offset",
                                     "cdp_sys_sourceversion", "datasource", "datasourceobject",
                                     "data_source", "data_source_object", "kq_record_id")][:3]):
                                fn = f"filter_{fi}"
                                flabel = dname.replace("_", " ").title()
                                ops.append({"operation": "upsert_filter_widget",
                                    "widget": {"type": "filter", "name": fn, "label": flabel,
                                        "source": {"name": cp["sdm_api"]},
                                        "parameters": {"isLabelHidden": False,
                                            "filterOption": {"objectName": cp["do_api"], "fieldName": dapi}}}})
                                ops.append({"operation": "place_widget_on_page",
                                    "pageName": "page_1",
                                    "placement": {"name": fn, "row": 6, "column": fi * 16, "rowspan": 1, "colspan": 16}})

                            # Viz widgets in Z layout
                            z_layouts = [
                                {"row": 8, "col": 0, "rs": 12, "cs": 48},
                                {"row": 21, "col": 0, "rs": 12, "cs": 23},
                                {"row": 21, "col": 25, "rs": 12, "cs": 23},
                                {"row": 34, "col": 0, "rs": 12, "cs": 48},
                            ]
                            for vi, vapi in enumerate(cp["viz_apis"][:4]):
                                wn = f"viz_{vi}"
                                ops.append({"operation": "upsert_visualization_widget",
                                    "widget": {"type": "visualization", "name": wn,
                                        "source": {"name": vapi}}})
                                if vi < len(z_layouts):
                                    zl = z_layouts[vi]
                                    ops.append({"operation": "place_widget_on_page",
                                        "pageName": "page_1",
                                        "placement": {"name": wn, "row": zl["row"], "column": zl["col"],
                                                     "rowspan": zl["rs"], "colspan": zl["cs"]}})

                            ops.append({"operation": "save_dashboard"})

                            raw2 = mcp.edit_dashboard(
                                dashboardIdOrApiName=dash_api, minorVersion=-1,
                                autosave=False, operations=ops)
                            if not raw2.get("isError"):
                                cp["dash_done"] = True
                                progress(q, "dash", f"Dashboard created with {len(ops)} ops: {dash_api}", -1)
                            else:
                                progress(q, "warn", f"Dashboard ops failed: {raw2.get('content', [{}])[0].get('text', '')[:200]}", -1)
                        else:
                            progress(q, "warn", f"Dashboard creation returned no name", -1)
                    except Exception as e:
                        progress(q, "warn", f"MCP dashboard failed: {e}", -1)

                    _save_cp(cp, slug, demo_dir)
                else:
                    progress(q, "warn", "All MCP vizzes failed — falling back to REST", -1)
                    mcp_available = False

            except Exception as e:
                progress(q, "warn", f"MCP viz/dash failed ({e}) — falling back to REST", -1)
                mcp_available = False

        if not template_deployed and not mcp_available and not cp.get("viz_done"):
            # --- REST fallback for viz creation ---
            try:
                from viz_builder import build_viz_payload
                from viz_validator import is_valid

                cp["viz_apis"] = []

                SYSTEM_DIMS = {"date", "record_id", "entity_id", "day_offset", "kq_record_id",
                           "datasourceobject", "datasource", "cdp_sys_sourceversion",
                           "data_source_object", "data_source"}
                user_dim_names = story_ordered([k for k in cp.get("dim_field_map", {}).keys()
                                                if k.lower().replace(" ", "_") not in SYSTEM_DIMS], story_config)

                brand = build_config.get("brand", {}) if build_config else {}
                style_overrides = {}
                if brand.get("primary"):
                    style_overrides["primary"] = brand["primary"]
                if brand.get("secondary"):
                    style_overrides["secondary"] = brand["secondary"]

                try:
                    from viz_templates import recommend_dashboard_vizzes
                    viz_plan = recommend_dashboard_vizzes(metric_config, user_dim_names)
                except ImportError:
                    viz_plan = [{"template": "trend_over_time", "metric_field": mc["field"],
                                 "label": f"{mc['label']} Over Time"} for mc in metric_config[:3]]

                for i, v in enumerate(viz_plan):
                    fm = {"measure": v["metric_field"], "date": "date"}
                    template = v.get("template", "trend_over_time")

                    if template == "bar_by_category" and user_dim_names:
                        fm = {"category": user_dim_names[i % len(user_dim_names)],
                              "amount": v["metric_field"]}
                    elif template == "stacked_bar" and len(user_dim_names) >= 2:
                        fm = {"category": user_dim_names[0],
                              "stack_dim": user_dim_names[1],
                              "amount": v["metric_field"]}
                    elif template == "donut" and user_dim_names:
                        fm = {"category": user_dim_names[i % len(user_dim_names)],
                              "amount": v["metric_field"]}

                    viz_name = f"{slug}_{v['metric_field']}"
                    payload = build_viz_payload(
                        template_name=template,
                        viz_name=viz_name,
                        viz_label=v.get("label", metric_config[0]["label"]),
                        sdm_api=cp["sdm_api"],
                        ws_api=cp["ws_api"],
                        do_api=cp["do_api"],
                        field_map=fm,
                        dim_field_map=cp.get("dim_field_map", {}),
                        measurements=cp.get("measurement_map", {}),
                        style_overrides=style_overrides if style_overrides else None,
                    )

                    ok, results = is_valid(payload)
                    if not ok:
                        progress(q, "warn", f"Viz validation failed for {v.get('label','')}: {results}", -1)

                    r_viz = req.post(
                        f"{sf_instance}/services/data/v66.0/tableau/visualizations?minorVersion=12",
                        headers=h, json=payload)
                    if r_viz.ok:
                        viz_api = r_viz.json().get("name", viz_name)
                        cp["viz_apis"].append(viz_api)
                        cp["all_viz_apis"].append(viz_api)
                        progress(q, "viz", f"Created viz {i+1}/{len(viz_plan)}: {v.get('label','')}", 70 + int(8 * ((i+1)/len(viz_plan))))
                    else:
                        progress(q, "warn", f"Viz {v.get('label','')} failed: {r_viz.text[:200]}", -1)

                _save_cp(cp, slug, demo_dir)
            except ImportError as e:
                progress(q, "warn", f"viz_builder not available ({e}) — skipping visualizations", -1)

            cp["viz_done"] = True
            _save_cp(cp, slug, demo_dir)

    if not cp.get("dash_done"):
        progress(q, "dash", "Assembling dashboard...", 80)
        try:
            from dashboard_builder import build_dashboard_payload
            sf_token, sf_instance = get_sf_token(config)
            h = sf_headers(sf_token)

            brand = build_config.get("brand", {}) if build_config else {}
            dash_style = {}
            if brand.get("primary"):
                c = brand["primary"].lstrip("#")
                r_c, g_c, b_c = int(c[:2], 16), int(c[2:4], 16), int(c[4:6], 16)
                tint = "#{:02x}{:02x}{:02x}".format(
                    round(r_c + (255 - r_c) * 0.90),
                    round(g_c + (255 - g_c) * 0.90),
                    round(b_c + (255 - b_c) * 0.90))
                dash_style["backgroundColor"] = tint
                dash_style["gutterColor"] = tint

            dash_payload = build_dashboard_payload(
                dash_name=f"{slug}_dashboard",
                dash_label=f"{company} Dashboard",
                ws_api=cp["ws_api"],
                sdm_api=cp["sdm_api"],
                viz_apis=cp.get("viz_apis", []),
                metric_apis=cp.get("metric_apis", []),
                style_overrides=dash_style if dash_style else None,
            )
            r_dash = req.post(
                f"{sf_instance}/services/data/v66.0/tableau/dashboards?minorVersion=12",
                headers=h, json=dash_payload)
            if r_dash.ok:
                cp["dash_api"] = r_dash.json().get("name", "")
                cp["all_dash_apis"].append(cp["dash_api"])
            else:
                progress(q, "warn", f"Dashboard failed: {r_dash.text[:200]}", -1)
        except (ImportError, Exception) as e:
            progress(q, "warn", f"Dashboard creation skipped: {e}", -1)

        cp["dash_done"] = True
        _save_cp(cp, slug, demo_dir)

    # --- Phase 6b: Dynamic (story-driven) dashboard ---
    if want_dynamic and not cp.get("composed_done"):
        progress(q, "dash", "Building the dynamic story-driven dashboard...", 88)
        _save_cp(cp, slug, demo_dir)  # the composer reads and writes the checkpoint file
        lead = metric_config[0] if metric_config else {}
        argv = ["--slug", slug, "--demo-dir", demo_dir, "--cleanup-first",
                "--signal-months", str(trend_window_months(story_config)),
                "--signal-direction", "up" if lead.get("sentiment") in ("up_is_bad", "down_is_good") else "down"]
        brand = (build_config or {}).get("brand") or {}
        if brand.get("primary"):
            argv += ["--brand-primary", brand["primary"]] + (["--brand-secondary", brand["secondary"]] if brand.get("secondary") else [])
        try:
            from compose_dashboard_runner import main as compose_main
            compose_main(argv)
        except SystemExit as e:  # the runner exits on missing checkpoint data
            progress(q, "warn", f"Dynamic dashboard stopped (exit {e.code}) — see the server log", -1)
        except Exception as e:
            progress(q, "warn", f"Dynamic dashboard failed (non-blocking): {str(e)[:200]}", -1)
        with open(os.path.join(demo_dir, f"{slug}_checkpoint.json")) as f:
            cp.update(json.load(f))
        if cp.get("composed_viz_apis"):
            cp["composed_done"] = True
            progress(q, "dash", f"Dynamic dashboard deployed: {cp.get('composed_dash_api')} ({len(cp['composed_viz_apis'])} vizzes)", 89)
            if not layout_template:
                # Dynamic only — it's the demo's dashboard for validation and asset linking
                cp["viz_apis"] = list(cp["composed_viz_apis"])
                cp["dash_api"] = cp.get("composed_dash_api")
        _save_cp(cp, slug, demo_dir)

    # --- Phase 7: Link assets to workspace ---
    progress(q, "assets", "Adding assets to workspace...", 90)
    try:
        sf_token, sf_instance = get_sf_token(config)
        h = sf_headers(sf_token)
        for viz_api in cp.get("viz_apis", []):
            req.post(f"{sf_instance}/services/data/v65.0/tableau/workspaces/{cp['ws_api']}/assets",
                     headers=h, json={"assetApiName": viz_api, "assetType": "visualization"})
        if cp.get("dash_api"):
            req.post(f"{sf_instance}/services/data/v65.0/tableau/workspaces/{cp['ws_api']}/assets",
                     headers=h, json={"assetApiName": cp["dash_api"], "assetType": "dashboard"})
    except Exception as e:
        progress(q, "warn", f"Asset linking failed: {e}", -1)

    # Concierge capture and the post-build row check read the data: if the ingest was still
    # running when the ingest step moved on, wait for it here (once, up to INGEST_WAIT_SECONDS)
    wait_for_ingest(config, cp, q)
    _save_cp(cp, slug, demo_dir)

    # --- Phase 7b: Concierge prompt testing (capture live responses for walkthrough) ---
    # Re-runs whenever no answer was captured yet — a failed capture doesn't block a retry
    data_only = bool((build_config or {}).get("data_only"))
    if not data_only and not concierge_captured(cp) and cp.get("sdm_api"):
        progress(q, "concierge", "Testing Concierge prompts...", 90)
        try:
            capture_concierge(cp, config, metric_config, story_config, q)
            _save_cp(cp, slug, demo_dir)
        except Exception as e:
            progress(q, "warn", f"Concierge testing skipped: {str(e)[:200]}", -1)

    if not data_only:
        progress(q, "walkthrough", "Generating walkthrough document...", 92)
        generate_walkthrough(slug, company, story_config, metric_config, "next", cp, demo_dir)

    # --- Phase 8: Post-build validation ---
    progress(q, "validate", "Running post-build validation...", 95)
    _validate_next_build(config, cp, metric_config, q, ingest_budget=0)

    from datetime import datetime as _dt
    cp["build_type"] = "next"
    cp["company"] = company
    cp["build_date"] = _dt.now().strftime("%Y-%m-%d %H:%M")
    _save_cp(cp, slug, demo_dir)
    return cp


# ---------------------------------------------------------------------------
# CRMA build
# ---------------------------------------------------------------------------

def crma_build(build_id, df, slug, company, config, metric_config, story_config, demo_dir, q, cp):
    csv_path = csv_build(build_id, df, slug, demo_dir, q)
    cp["csv_done"] = True
    cp["csv_path"] = csv_path
    _save_cp(cp, slug, demo_dir)

    progress(q, "crma", "Uploading dataset to CRM Analytics...", 30)
    try:
        from connections import get_sf_token, sf_headers
        from crma_uploader import upload_dataset, build_metadata, fields_from_metric_config
        from crma_dashboard_builder import find_or_create_app

        sf_token, sf_instance = get_sf_token(config)
        dims = story_config.get("dimensions", [])
        fields_spec = fields_from_metric_config(metric_config, dims)
        metadata = build_metadata(slug, slug.replace("_", " ").title(), fields_spec)

        # Sanitize column names for CRMA (no spaces, snake_case)
        # Drop internal columns that aren't in the metadata
        import re as _re
        drop_cols = [c for c in df.columns if c.lower().replace(" ", "_") in
                     ("entity_id", "day_offset", "kq_record_id")]
        crma_df = df.drop(columns=drop_cols, errors="ignore")
        def _crma_safe(s):
            s = _re.sub(r'[^a-zA-Z0-9_]', '_', s).lower()
            return _re.sub(r'_+', '_', s).strip('_')
        crma_df = crma_df.rename(columns={c: _crma_safe(c) for c in crma_df.columns})
        csv_buf = io.BytesIO()
        crma_df.to_csv(csv_buf, index=False)
        csv_bytes = csv_buf.getvalue()

        # Find or create the CRMA app FIRST (upload needs the app ID, not the name)
        app_id = find_or_create_app(sf_instance, sf_token, f"{company} Analytics")

        result = upload_dataset(sf_instance, sf_token, slug, slug.replace("_", " ").title(),
                                metadata, csv_bytes, operation="Overwrite",
                                app_name=app_id)
        job_id, dataset_id = result
        cp["crma_dataset_id"] = dataset_id
        cp["crma_dataset_name"] = slug
        progress(q, "crma", "Dataset uploaded", 60)

        # Set percentage formatting on rate fields via XMD
        try:
            from crma_uploader import set_percentage_fields
            rate_fields = [_crma_safe(mc["field"]) for mc in metric_config if is_percent_metric(mc)]
            if rate_fields and dataset_id:
                ok = set_percentage_fields(sf_instance, sf_token, dataset_id, rate_fields)
                if ok:
                    progress(q, "crma", f"Percentage formatting applied to {len(rate_fields)} fields", -1)
        except Exception as e:
            progress(q, "warn", f"CRMA percentage formatting failed (non-blocking): {e}", -1)

        # Create CRMA dashboard from golden template
        progress(q, "crma", "Building CRM Analytics dashboard from template...", 65)
        try:
            from crma_dashboard_builder import upsert_dashboard

            golden_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "crma_golden_template.json")
            with open(golden_path) as _gf:
                state = json.load(_gf)

            dims = story_config.get("dimensions", [])
            _sanitize = lambda s: _re.sub(r'_+', '_', _re.sub(r'[^a-zA-Z0-9_]', '_', s)).strip('_').lower()
            safe_dims = [_sanitize(d) for d in dims]
            safe_metrics = [_sanitize(mc["field"]) for mc in metric_config]

            # Determine the demo's date field name (sanitized to match CRMA dataset)
            date_col = story_config.get("date_field", "Date")
            safe_date = _sanitize(date_col)

            # Substitute dataset references (safe — IDs and names are unique)
            state_str = json.dumps(state)
            state_str = state_str.replace("biw_incentive", slug)
            state_str = state_str.replace("0Fbfj0000010m0rCAA", dataset_id)
            state_str = state_str.replace("BI Worldwide Sales Incentive", f"{company} Analytics")
            # Remap date time-dimension fields if the demo uses a different date column
            if safe_date != "date":
                state_str = state_str.replace("date_Year", f"{safe_date}_Year")
                state_str = state_str.replace("date_Month", f"{safe_date}_Month")
                # Also replace bare "date" references in the date selector step
                # (careful: only replace the exact dataset group reference, not substrings)
            state = json.loads(state_str)

            # Map ALL golden template fields to this demo's fields
            # Golden: 5 metrics + 3 dims; demo may have fewer
            golden_metrics = ["participation_rate", "goal_achievement_rate", "redemption_rate", "active_reps", "points_per_rep"]
            golden_dims = ["vertical", "program_type", "client_name"]
            field_map = {}
            for i, gm in enumerate(golden_metrics):
                field_map[gm] = safe_metrics[i] if i < len(safe_metrics) else safe_metrics[0]
                field_map[f"avg_{gm}"] = f"avg_{field_map[gm]}"
            for i, gd in enumerate(golden_dims):
                field_map[gd] = safe_dims[i] if i < len(safe_dims) else safe_dims[0]
            if safe_date != "date":
                field_map["date"] = safe_date

            # Substitute fields in step queries AND widget parameters
            # Skip dict KEYS (widget/step names like "w_filter_vertical") — only replace VALUES
            def _sub_field_values(obj):
                """Recursively replace field_map values in strings, lists, and dict values (not keys)."""
                if isinstance(obj, str):
                    for old_f, new_f in field_map.items():
                        obj = obj.replace(old_f, new_f)
                    return obj
                elif isinstance(obj, list):
                    return [_sub_field_values(v) for v in obj]
                elif isinstance(obj, dict):
                    return {k: _sub_field_values(v) for k, v in obj.items()}
                return obj

            for step in state.get("steps", {}).values():
                q_obj = step.get("query", {})
                # Compact JSON query string format
                if isinstance(q_obj.get("query"), str):
                    q_obj["query"] = _sub_field_values(q_obj["query"])
                # Sources/columns format (lens queries)
                for src in q_obj.get("sources", []):
                    src["columns"] = _sub_field_values(src.get("columns", []))
                    src["groups"] = _sub_field_values(src.get("groups", []))
                # Chart config embedded in step (plots, columnMap, dimensionAxis, etc.)
                if "visualizationParameters" in step:
                    step["visualizationParameters"] = _sub_field_values(step["visualizationParameters"])

            # Also substitute in widget parameters (chart plots, columnMap, etc.)
            for wdef in state.get("widgets", {}).values():
                params = wdef.get("parameters", {})
                for pkey in list(params.keys()):
                    if pkey in ("step", "title"):
                        continue  # skip step refs and titles (handled separately)
                    params[pkey] = _sub_field_values(params[pkey])

            # Decode HTML entities in SAQL queries
            import html as _html_mod
            for step in state.get("steps", {}).values():
                q_obj = step.get("query", {})
                if isinstance(q_obj, dict) and "query" in q_obj:
                    q_obj["query"] = _html_mod.unescape(q_obj["query"])

            # Update widget titles to match this demo's metric/dimension names
            golden_labels = ["Participation Rate", "Goal Achievement", "Redemption", "Active Reps", "Points per Rep"]
            golden_short_labels = ["Participation", "Goal Achievement", "Redemption", "Active Reps", "Points per Rep"]
            golden_dim_labels = ["Vertical", "Program"]
            new_labels = [mc.get("label", mc["field"]) for mc in metric_config]
            new_dim_labels = dims[:len(golden_dim_labels)]
            label_map = {}
            for i, gl in enumerate(golden_labels):
                label_map[gl] = new_labels[i] if i < len(new_labels) else new_labels[0]
            for i, gl in enumerate(golden_short_labels):
                if gl not in label_map:
                    label_map[gl] = new_labels[i] if i < len(new_labels) else new_labels[0]
            for i, gl in enumerate(golden_dim_labels):
                label_map[gl] = new_dim_labels[i] if i < len(new_dim_labels) else new_dim_labels[0]
            # Also map the chart titles
            label_map["Goal Attainment"] = new_labels[1] if len(new_labels) > 1 else new_labels[0]
            label_map["Goal and Participation Rates"] = f"{new_labels[1]} and {new_labels[0]}" if len(new_labels) > 1 else new_labels[0]

            for wdef in state.get("widgets", {}).values():
                params = wdef.get("parameters", {})
                title = params.get("title")
                if isinstance(title, str) and title in label_map:
                    params["title"] = label_map[title]
                elif isinstance(title, dict):
                    lbl = title.get("label", "")
                    if lbl in label_map:
                        title["label"] = label_map[lbl]

            # Strip read-only fields the Wave API rejects on POST
            for step in state.get("steps", {}).values():
                step.pop("label", None)
                step.pop("isGlobal", None)
                step.pop("broadcastFacet", None)
                for ds in step.get("datasets", []):
                    ds.pop("url", None)
                    ds.pop("label", None)
            # Strip page labels in gridLayouts
            for gl in state.get("gridLayouts", []):
                for page in gl.get("pages", []):
                    page.pop("label", None)

            # Rebuilds update the saved dashboard in place instead of adding a copy
            dash_id = upsert_dashboard(
                sf_instance=sf_instance,
                sf_token=sf_token,
                dashboard_label=f"{company} — Analytics Dashboard",
                state=state,
                app_id=app_id,
                description=f"CRM Analytics dashboard for {company} demo",
                dashboard_id=cp.get("crma_dashboard_id"),
            )
            if dash_id:
                cp["crma_dashboard_id"] = dash_id
                progress(q, "crma", f"CRMA dashboard ready: {dash_id}", 80)
            else:
                progress(q, "warn", "CRMA dashboard creation returned no ID", -1)
        except Exception as e:
            progress(q, "warn", f"CRMA dashboard failed (non-blocking): {e}", -1)

    except Exception as e:
        progress(q, "warn", f"CRMA upload failed: {e}", -1)

    progress(q, "walkthrough", "Generating walkthrough document...", 85)
    generate_walkthrough(slug, company, story_config, metric_config, "crma", cp, demo_dir)

    from datetime import datetime as _dt
    cp["build_type"] = "crma"
    cp["company"] = company
    cp["build_date"] = _dt.now().strftime("%Y-%m-%d %H:%M")
    _save_cp(cp, slug, demo_dir)
    return cp


# ---------------------------------------------------------------------------
# Main build entry point
# ---------------------------------------------------------------------------

REBUILD_INPUT_KEYS = ("company", "demo_name", "industry", "use_case", "audience", "notes", "research_depth", "advanced",
                      "outputs", "dashboard_templates", "dashboard_template", "brand", "data_app",
                      "pulse_profile_key", "next_profile_key", "crma_profile_key")


def demo_slug(demo_name):
    """The demo folder name a Build page demo name maps to (run_build's rule)."""
    return re.sub(r"[^a-z0-9]+", "_", (demo_name or "").lower()).strip("_")


def rebuild_config(slug):
    """What an exact rebuild needs from a built demo: its saved story (`story_config`) and the Build page inputs
    (`_build_inputs`; older demos get what their checkpoint holds). None when the demo has no saved story."""
    path = PROJECT_ROOT / "demos" / slug / f"{slug}_checkpoint.json"
    if not path.exists():
        return None
    cp = json.loads(path.read_text())
    story = cp.get("story_config")
    if not story or not story.get("metric_config"):
        return None
    inputs = dict(cp.get("_build_inputs") or {})
    inputs.setdefault("company", cp.get("company") or story.get("company") or slug)
    inputs.setdefault("audience", story.get("audience") or (cp.get("story") or {}).get("audience", ""))
    inputs.setdefault("outputs", cp.get("_outputs") or {})
    for key, cp_key in (("pulse_profile_key", "_pulse_profile_key"), ("next_profile_key", "_next_profile_key")):
        if not inputs.get(key) and cp.get(cp_key):
            inputs[key] = cp[cp_key]
    # The demo name decides the folder: keep this one, or the rebuild lands in a new demo
    if demo_slug(inputs.get("demo_name")) != slug:
        inputs["demo_name"] = inputs["company"] if demo_slug(inputs["company"]) == slug else slug
    return {"slug": slug, "story_config": story, "inputs": inputs, "built": cp.get("build_date", "")}


def run_build(build_id, build_config, progress_queue):
    """Main entry point — called from background thread."""
    q = progress_queue
    try:
        company = build_config["company"]
        demo_name = build_config.get("demo_name", "") or company
        slug = re.sub(r"[^a-z0-9]+", "_", demo_name.lower()).strip("_")
        story_config = build_config["story_config"]
        metric_config = story_config["metric_config"]
        outputs = build_config.get("outputs", {})

        demo_dir = str(PROJECT_ROOT / "demos" / slug)
        os.makedirs(demo_dir, exist_ok=True)

        start_build_log(q, os.path.join(demo_dir, f"{slug}_build.log"),
                        f"=== AIO Build Log — {company} — {TODAY.isoformat()} ===\n")

        cp_path = os.path.join(demo_dir, f"{slug}_checkpoint.json")
        if os.path.exists(cp_path):
            with open(cp_path) as f:
                cp = json.load(f)
            if build_config.get("fresh_rebuild"):
                # Existing Demo -> Use with "remove the existing assets first": the earlier build's assets
                # (data apps, dashboards, SDMs, streams with their rows) go, the story and inputs stay
                import demo_cleanup
                progress(q, "init", "Removing the demo's existing assets before rebuilding...", 0)
                for line in demo_cleanup.remove_everything(slug, cp):
                    progress(q, "init", f"  {line}", -1)
                cp = demo_cleanup.fresh_checkpoint(cp)
                _save_cp(cp, slug, demo_dir)
        else:
            cp = {"all_ws_apis": [], "all_sdm_apis": [], "all_viz_apis": [], "all_dash_apis": []}

        from connections import load_config, load_full_config, set_active_profile

        # Per-output profile keys — each output can use a different connection
        pulse_profile = build_config.get("pulse_profile_key") or build_config.get("profile_key")
        next_profile = build_config.get("next_profile_key") or build_config.get("profile_key")
        crma_profile = build_config.get("crma_profile_key") or build_config.get("profile_key")

        # Default config for non-output-specific operations (data gen, etc.)
        default_profile = next_profile or pulse_profile or crma_profile
        if default_profile:
            full = load_full_config()
            if default_profile in full.get("profiles", {}):
                set_active_profile(full, default_profile)
        config = load_config(default_profile)

        # Pre-load per-output configs (only if they differ from default)
        pulse_config = load_config(pulse_profile) if pulse_profile and pulse_profile != default_profile else config
        next_config = load_config(next_profile) if next_profile and next_profile != default_profile else config
        crma_config = load_config(crma_profile) if crma_profile and crma_profile != default_profile else config

        advanced = build_config.get("advanced", {})

        # Invalidate checkpoint if the connection or build outputs changed
        cp_profile = cp.get("_profile_key")
        cp_outputs = cp.get("_outputs")
        current_outputs = {k: v for k, v in outputs.items() if v}
        if cp_profile and cp_profile != default_profile:
            progress(q, "init", f"Connection changed ({cp_profile} → {default_profile}) — resetting checkpoint", -1)
            progress(q, "init", "Connection changed — rebuilding from scratch...", 0)
            # (streams and CRM records stay behind in the old org; they aren't tracked across a connection change)
            cp = {"all_ws_apis": cp.get("all_ws_apis", []), "all_sdm_apis": cp.get("all_sdm_apis", []),
                  "all_viz_apis": cp.get("all_viz_apis", []), "all_dash_apis": cp.get("all_dash_apis", [])}
        elif cp.get("schema_fields_sig") and cp["schema_fields_sig"] != schema_signature(story_config, metric_config):
            # Same demo, different metrics or dimensions: the stream, SDM and dashboard on the old
            # fields can't be resumed. Rebuild, keeping the lists of what to clean up.
            progress(q, "init", "Story changed (different metrics or dimensions) — rebuilding from scratch...", 0)
            keep = {"all_ws_apis", "all_sdm_apis", "all_viz_apis", "all_dash_apis", "all_stream_names",
                    "crm_account_ids", "crm_ids_scoped", "crm_external_id_prefix"}
            cp = {k: v for k, v in cp.items() if k in keep}
        elif cp_outputs and cp_outputs != current_outputs:
            progress(q, "init", "Build outputs changed — resetting checkpoint", -1)
            progress(q, "init", "Build outputs changed — rebuilding...", 0)
            keep = {"all_ws_apis", "all_sdm_apis", "all_viz_apis", "all_dash_apis", "all_stream_names",
                    "crm_account_ids", "crm_ids_scoped", "crm_external_id_prefix", "story", "company"}
            cp = {k: v for k, v in cp.items() if k in keep}
        cp["_profile_key"] = default_profile
        # Per-output connections, so deleting the demo later cleans up the orgs it was built in
        cp["_next_profile_key"] = next_profile if outputs.get("next") else cp.get("_next_profile_key")
        cp["_pulse_profile_key"] = pulse_profile if outputs.get("pulse") else cp.get("_pulse_profile_key")
        cp["_outputs"] = current_outputs
        # What the Build page sent (the story itself is saved as story_config): Existing Demo → Use loads it back,
        # so a rebuild is the same demo instead of a freshly researched one
        cp["_build_inputs"] = {k: build_config.get(k) for k in REBUILD_INPUT_KEYS}
        if isinstance(cp["_build_inputs"].get("notes"), str):
            cp["_build_inputs"]["notes"] = cp["_build_inputs"]["notes"][:20000]
        _save_cp(cp, slug, demo_dir)

        # Save story context to checkpoint for /close-loop and /studio interop
        if not cp.get("story"):
            primary = [mc for mc in metric_config if mc.get("is_primary")]
            dims = story_config.get("dimensions", [])
            cp["story"] = {
                "headline": story_config.get("story_summary", ""),
                "signal_description": story_config.get("signal_description", ""),
                "primary_metric": primary[0]["label"] if primary else (metric_config[0]["label"] if metric_config else ""),
                "dimensions": dims,
                "dimension_values": story_config.get("dimension_values", {}),
                "metric_config": metric_config,
                "audience": story_config.get("audience", build_config.get("audience", "")),
                "root_cause": story_config.get("root_cause", ""),
                "entity_field": "entity_id",
                "signal_onset": story_config.get("signal_onset", -3),
                "signal_plan": story_config.get("signal_plan", {}),
            }
            cp["company"] = company
            cp["build_type"] = "next" if outputs.get("next") else "pulse" if outputs.get("pulse") else "csv"
            _save_cp(cp, slug, demo_dir)

        progress(q, "init", "Generating data...", 0)
        # The signal's onset sets the comparison window Concierge uses (business
        # preferences + Concierge prompts), so it must travel with the story
        apply_signal_plan(story_config)
        if "signal_onset" in advanced:
            story_config["signal_onset"] = advanced["signal_onset"]
        advanced = {**advanced, "signal_onset": story_config["signal_onset"]}
        cp["story_config"] = story_config  # full story, so rebuilds keep the overview
        df = generate_data(story_config, q, advanced=advanced)

        if outputs.get("csv"):
            csv_build(build_id, df, slug, demo_dir, q)

        if outputs.get("pulse"):
            progress(q, "pulse", "Starting Pulse build...", 15)
            pulse_build(build_id, df, slug, company, pulse_config, metric_config, story_config, demo_dir, q, cp, build_config)

        if outputs.get("next"):
            progress(q, "next", "Starting Tableau Next build...", 10)
            next_build(build_id, df, slug, company, next_config, metric_config, story_config, demo_dir, q, cp, build_config)

        if outputs.get("crma"):
            progress(q, "crma", "Starting CRM Analytics build...", 10)
            crma_build(build_id, df, slug, company, crma_config, metric_config, story_config, demo_dir, q, cp)

        if (build_config.get("data_app") or {}).get("platforms"):
            data_app_build(slug, demo_dir, cp, build_config, q)

        if outputs.get("pulse") or outputs.get("next") or outputs.get("crma"):
            take_walkthrough_pictures(slug, demo_dir, cp, q)

        note = "".join(f" ⚠ {cp[k]}" for k in ("template_warning", "data_app_warning") if cp.get(k))
        progress(q, "done", f"Build complete! Demo saved to demos/{slug}/{note}", 100)

    except Exception as e:
        progress(q, "error", f"Build failed: {str(e)[:500]}", -1)


# ---------------------------------------------------------------------------
# Checkpoint helper
# ---------------------------------------------------------------------------

def _save_cp(cp, slug, demo_dir):
    path = os.path.join(demo_dir, f"{slug}_checkpoint.json")
    with open(path, "w") as f:
        json.dump(cp, f, indent=2, default=str)


if __name__ == "__main__":
    # python3 web-ui/builder.py concierge <slug> — re-ask a built demo's Concierge
    # questions and update its walkthrough (e.g. Tableau Next wasn't on at build time)
    if sys.argv[1:2] == ["concierge"] and len(sys.argv) > 2:
        _slug = sys.argv[2]
        _res = recapture_concierge(_slug, str(PROJECT_ROOT / "demos" / _slug))
        print(f"Captured {_res['captured']} of {_res['total']} Concierge answers")
        if _res["error"]:
            print(f"Error: {_res['error']}")
            sys.exit(1)
    else:
        print("Usage: python3 web-ui/builder.py concierge <slug>")
        sys.exit(2)
