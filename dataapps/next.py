"""Tableau Next data apps: Claude writes the app from the semantic model and the demo's story; AIO checks
every query against the model, then creates, publishes and deploys it through the tableau-next-pilot MCP
(the data app tools: create_data_app, edit_data_app, publish_data_app, get_data_app_deploy_status).

Why queries are checked here: the MCP's own query check (check_data_app_queries) runs inside a preview
that only Claude Desktop / claude.ai render, so from AIO (and Claude Code) it stays "pending" forever.
The server still builds and checks the page itself when it publishes.
"""

import html
import json
import os
import re
import time

from dataapps import common as C

import aio_http as requests  # noqa: E402

API = "v65.0"
ALLOWED_IMPORTS = {
    "react",
    "@analytics/data-app-ui-kit/components/react/PageShell",
    "@analytics/data-app-ui-kit/components/react/connected/AppHeader",
    "@analytics/data-app-ui-kit/components/react/connected/FilterPanel",
    "@analytics/data-app-ui-kit/components/react/KpiStrip",
    "@analytics/data-app-ui-kit/components/react/connected/KpiTile",
    "@analytics/data-app-ui-kit/components/react/connected/FindingSection",
    "@analytics/data-app-ui-kit/components/react/ChartRow",
    "@analytics/data-app-ui-kit/components/react/connected/Chart",
    "@analytics/data-app-ui-kit/components/react/connected/DumbbellChart",
    "@analytics/data-app-ui-kit/components/react/connected/DataTable",
    "@analytics/data-app-ui-kit/components/react/CaveatBox",
    # For the page's own visuals (a map, a diagram, anything the kit's charts don't draw)
    "@analytics/data-app-sdk",
    "@analytics/data-app-ui-kit/components/react/ChartCard",
    "@analytics/data-app-ui-kit/components/react/Skeleton",
    "@analytics/data-app-ui-kit/charts/react/useContainerWidth",
}
# How the page's own visuals read a query. The org's UI kit decides: since ~2026-12-10 orgs ship
# connected/Query (and reject useQuery outside it, rule source-safety/no-data-hook) and no longer ship
# connected/QueryBoundary; orgs not yet upgraded have only QueryBoundary. A build starts on "query" and
# switches when the server says the module isn't there (kit_from_findings).
KITS = {
    "query": {
        "imports": {"@analytics/data-app-ui-kit/components/react/connected/Query"},
        "import_lines": "import { Query } from '@analytics/data-app-ui-kit/components/react/connected/Query';",
        "data": """- Data: read a query only through `<Query id="<queryId>" skeleton={<Skeleton variant="chart" height={420} />}>{(q) => <YourVisual rows={(q.result as {rows?: Record<string, unknown>[]})?.rows ?? []} />}</Query>`,
  inside `<ChartCard title="…">`. The rows are keyed by the query's field aliases; read numbers with
  `numericCellValue(row[alias])`. Query's children must be a function (it calls it with the query state once the
  data is ready). Never call `useQuery`: the server rejects it outside Query (source-safety/no-data-hook), and
  there is no QueryBoundary in this org's kit.""",
    },
    "boundary": {
        "imports": {"@analytics/data-app-sdk/react",
                    "@analytics/data-app-ui-kit/components/react/connected/QueryBoundary"},
        "import_lines": "import { useQuery } from '@analytics/data-app-sdk/react';\n"
                        "import { QueryBoundary } from '@analytics/data-app-ui-kit/components/react/connected/QueryBoundary';",
        "data": """- Data: `const q = useQuery('<queryId>')`; the rows are `(q.result as {rows?: Record<string, unknown>[]})?.rows ?? []`,
  keyed by the query's field aliases; read numbers with `numericCellValue(row[alias])`. Wrap the visual in
  `<ChartCard title="…"><QueryBoundary queryId="…" skeleton={<Skeleton variant="chart" height={420} />}>{() => <YourVisual />}</QueryBoundary></ChartCard>`.
  QueryBoundary's children must be a function (it calls them once the data is ready); `<YourVisual />` on its own
  crashes the page in the org with "f is not a function". There is no connected/Query in this org's kit.""",
    },
}
DEFAULT_KIT = "query"
AGG = {"sum": "SUM", "avg": "AVG", "min": "MIN", "max": "MAX", "count": "COUNT"}
AGG_FN = re.compile(r"\b(SUM|AVG|COUNTD?|MIN|MAX|MEDIAN)\s*\(", re.I)
# App filterType -> gateway unifiedFilter operator (the ones verified on the gateway)
FILTER_OPS = {"in": "In", "notIn": "NotIn", "match": "Equals"}
COMPARE_OPS = {">": "GreaterThan", "<": "LessThan"}
MAX_AUTHOR_TRIES = 3
MAX_PUBLISH_FIXES = 2


# ── Org, REST and MCP ─────────────────────────────────────────────────────────

def org_for(profile):
    import transfer_assets as xa
    return xa.Org(profile, allow_browser=False)


def rest(org, method, path, **kw):
    return requests.request(method, f"{org.instance}/services/data/{path}", headers=org.headers(), timeout=180, **kw)


def mcp_for(org):
    import sys
    sys.path.insert(0, os.path.join(C.ROOT, "web-ui"))
    from mcp_client import MCPClient
    client = MCPClient(org.config)
    if not client.available:
        raise SystemExit(f"{org.label} has no MCP login. Authorize MCP for this connection on Connections first.")
    return client


class MCPError(RuntimeError):
    pass


DATA_APPS_OFF = ("{org} has no data app tools on its Tableau Next MCP server, so the app can't be created. "
                 "Turn on Setup → Tableau Next Features → Data Apps (Beta) in the org (there's no API for it), "
                 "then build again: AIO reuses the data it already loaded.")


def require_data_app_tools(org):
    """Stop before any work if the org's MCP server doesn't list create_data_app: without the Data Apps (Beta)
    toggle the call fails at the draft step with 'Tool not found: create_data_app' (after the data was loaded)."""
    try:
        res = mcp_for(org).list_tools() or {}
    except RuntimeError as e:
        print(f"  couldn't list the MCP tools ({str(e)[:200]}); carrying on", flush=True)
        return
    names = {t.get("name") for t in res.get("tools", []) if isinstance(t, dict)}
    if "create_data_app" not in names and not res.get("nextCursor"):   # a later page could still hold it
        raise SystemExit(DATA_APPS_OFF.format(org=org.label))


def mcp_call(client, tool, args):
    """Call a data app tool and return its JSON payload; an error result raises MCPError with its text."""
    try:
        res = client.call_tool(tool, args) or {}
    except RuntimeError as e:
        raise MCPError(str(e))
    text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
    if res.get("isError"):
        raise MCPError(text or json.dumps(res)[:800])
    if res.get("structuredContent"):
        return res["structuredContent"]
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {"text": text}


# ── Sources ──────────────────────────────────────────────────────────────────

def sources(profile):
    """Semantic models and workspaces in the org, with the AIO demos built on this connection first."""
    org = org_for(profile)
    r = rest(org, "GET", f"{API}/ssot/semantic/models", params={"limit": 200})
    models = [{"apiName": m["apiName"], "label": html.unescape(m.get("label", m["apiName"]))}
              for m in (r.json().get("items", []) if r.ok else [])]
    r = rest(org, "GET", "v66.0/tableau/workspaces", params={"limit": 200})
    workspaces = [{"id": w["id"], "name": w["name"], "label": html.unescape(w.get("label", w["name"]))}
                  for w in (r.json().get("workspaces", []) if r.ok else [])]
    return {"demos": C.aio_demos("next", profile), "models": models, "workspaces": workspaces,
            "instance": org.instance}


def model_profile(org, sdm):
    """The fields the app can use: dimensions, measures, governed calcs and metrics, the date to trend on."""
    r = rest(org, "GET", f"{API}/ssot/semantic/models/{sdm}", params={"includeModelContent": "true"})
    if not r.ok:
        raise SystemExit(f"Couldn't read semantic model {sdm}: {r.status_code} {r.text[:300]}")
    m = r.json()
    prof = {"sdm": m["apiName"], "label": html.unescape(m.get("label", "")), "dimensions": [], "measures": [],
            "calc_measures": [], "calc_dimensions": [], "metrics": [], "date": None, "entity": None}
    for do in m.get("semanticDataObjects", []):
        obj = do["apiName"]
        for d in do.get("semanticDimensions", []):
            if d.get("dataObjectFieldName") == "entity_id__c":
                prof["entity"] = f"{obj}.{d['apiName']}"   # hidden, but a page can group by it (one mark per entity)
            if not d.get("isVisible", True):
                continue
            item = {"ref": f"{obj}.{d['apiName']}", "label": html.unescape(d.get("label", "")),
                    "type": d.get("dataType"), "description": html.unescape(d.get("description", ""))}
            prof["dimensions"].append(item)
            if d.get("dataType") in ("Date", "DateTime") and not prof["date"]:
                prof["date"] = f"[{obj}].[{d['apiName']}]"
        for x in do.get("semanticMeasurements", []):
            if x.get("isVisible", True) and x.get("aggregationType") not in (None, "None"):
                prof["measures"].append({"ref": f"{obj}.{x['apiName']}", "label": html.unescape(x.get("label", "")),
                                         "aggregation": x.get("aggregationType"),
                                         "sentiment": x.get("sentiment", "")})
    for c in m.get("semanticCalculatedMeasurements", []):
        if c.get("isVisible", True):
            prof["calc_measures"].append({"apiName": c["apiName"], "label": html.unescape(c.get("label", "")),
                                          "dataType": c.get("dataType"), "expression": html.unescape(c.get("expression", "")),
                                          "directionality": c.get("directionality", "")})
    for c in m.get("semanticCalculatedDimensions", []):
        if c.get("isVisible", True):
            prof["calc_dimensions"].append({"apiName": c["apiName"], "label": html.unescape(c.get("label", "")),
                                            "dataType": c.get("dataType")})
            if c.get("dataType") in ("Date", "DateTime"):
                prof["date"] = f"[{c['apiName']}]"   # the self-healing Display Date beats the stored date
    for x in m.get("semanticMetrics", []):
        prof["metrics"].append({"apiName": x["apiName"], "label": html.unescape(x.get("label", ""))})
    return prof


# ── App query -> gateway request ───────────────────────────────────────────────

def _wire_field(f):
    alias = f.get("alias")
    if f.get("field"):
        obj, _, name = f["field"].rpartition(".")
        expr = {"tableField": {"tableName": obj, "name": name}} if obj else {"semanticField": {"name": name}}
        out = {"expression": expr, "alias": alias or name}
        if f.get("aggregation"):
            agg = AGG.get(f["aggregation"])
            if not agg:
                raise ValueError(f'aggregation "{f["aggregation"]}" is not one of sum, avg, min, max, count')
            return {**out, "semanticAggregationMethod": f"SEMANTIC_AGGREGATION_METHOD_{agg}", "rowGrouping": False}
        return {**out, "rowGrouping": True}
    if f.get("calculatedFieldApiName"):
        if f.get("role") not in ("measure", "dimension"):
            raise ValueError(f'{f["calculatedFieldApiName"]}: role must be "measure" or "dimension"')
        out = {"expression": {"semanticField": {"name": f["calculatedFieldApiName"]}},
               "alias": alias or f["calculatedFieldApiName"]}
        if f["role"] == "measure":
            return {**out, "semanticAggregationMethod": "SEMANTIC_AGGREGATION_METHOD_USER_AGG", "rowGrouping": False}
        return {**out, "rowGrouping": True}
    if f.get("calculation"):
        if not alias:
            raise ValueError(f'calculation "{f["calculation"][:40]}" needs an alias')
        if f.get("aggregation") or AGG_FN.search(f["calculation"]):
            return {"expression": {"calculatedField": {"name": alias, "expression": f["calculation"], "syntax": "Tua",
                                                       "calculatedMeasureExpression": {"measureOutputType": "SEMANTIC_MEASUREMENT_TYPE_NUMBER"}}},
                    "alias": alias, "semanticAggregationMethod": "SEMANTIC_AGGREGATION_METHOD_USER_AGG", "rowGrouping": False}
        return {"expression": {"calculatedField": {"name": alias, "expression": f["calculation"], "syntax": "Tua",
                                                   "calculatedDimensionExpression": {}}},
                "alias": alias, "rowGrouping": True}
    raise ValueError(f"field {json.dumps(f)[:80]} sets none of field / calculatedFieldApiName / calculation")


def _wire_filter(flt):
    """A gateway filter for an app filter, or None when the gateway form isn't verified (checked without it)."""
    ft, field = flt.get("filterType"), flt.get("field")
    if not isinstance(field, str):
        return None
    if ft in ("in", "notIn"):
        vals = flt.get("values")
        vals = vals if isinstance(vals, list) else [vals]
        return {"fields": [{"model": field}], "operator": FILTER_OPS[ft], "values": [str(v) for v in vals]} if vals else None
    if ft == "match":
        return {"fields": [{"model": field}], "operator": "Equals", "values": [str(flt.get("value"))]}
    if ft == "comparison" and flt.get("operator") in COMPARE_OPS:
        return {"fields": [{"model": field}], "operator": COMPARE_OPS[flt["operator"]], "values": [str(flt.get("value"))]}
    if ft == "nullity":
        return {"fields": [{"model": field}], "operator": "IsNull" if flt.get("isNull", True) else "NotIn", "values": []}
    return None


def to_gateway(kind, q):
    """(gateway body key, body) for an app query, plus the notes on parts not checked."""
    notes = []
    if kind == "metric":
        body = {"modelApiName": q["sourceName"], "submetricDefinition": {"metricApiName": q["metric"]}}
        if q.get("timeGrain"):
            body["timeGrain"] = q["timeGrain"].capitalize()
        if q.get("dimensions"):
            body["additionalDimensions"] = [{"tableFieldReference": {"tableApiName": d.rpartition(".")[0],
                                                                     "fieldApiName": d.rpartition(".")[2]}}
                                            for d in q["dimensions"]]
        if q.get("limit"):
            body["limitOptions"] = {"limit": q["limit"]}
        return "structuredMetricQuery", body, notes
    body = {"fields": [_wire_field(f) for f in q.get("fields", [])]}
    filters = []
    for flt in q.get("filters") or []:
        w = _wire_filter(flt)
        if w:
            filters.append(w)
        else:
            notes.append(f"{flt.get('filterType')} filter on {flt.get('field')} not checked")
    if filters:
        body["filter"] = {"unifiedFilter": {"filters": filters, "filterLogic": " AND ".join(str(i + 1) for i in range(len(filters)))}}
    opts = {}
    if q.get("limit"):
        opts["limitOptions"] = {"limit": q["limit"]}
    if q.get("sort"):
        opts["sortOrders"] = [{"simpleSortOrder": {"sortByFieldAlias": s["alias"], "sortingOrder": s.get("direction", "asc").upper()}}
                              for s in q["sort"]]
    if opts:
        body["options"] = opts
    return "structuredSemanticQuery", body, notes


def run_query(org, sdm, kind, q):
    """Run one app query through the semantic engine gateway: (rows as dicts, error text or None, notes)."""
    try:
        key, body, notes = to_gateway(kind, q)
    except (ValueError, KeyError) as e:
        return [], str(e), []
    r = rest(org, "POST", f"{API}/semantic-engine/gateway",
             json={"semanticModelApiName": sdm, "dataspace": "default", "source": "tua", key: body})
    if r.status_code not in (200, 201):
        try:
            msg = r.json()[0].get("message", r.text)
        except (ValueError, KeyError, IndexError, TypeError):
            msg = r.text
        msg = re.sub(r"TraceId: \S+ ", "", msg)
        return [], msg[:600], notes
    res = r.json().get("queryResults", {})
    meta = res.get("queryMetadata", {}).get("fields", {})
    cols = sorted(meta, key=lambda c: meta[c].get("placeInOrder", 0))
    rows = [dict(zip(cols, [html.unescape(v) if isinstance(v, str) else v for v in row.get("values", [])]))
            for row in res.get("queryData", {}).get("rows", [])]
    return rows, None, notes


# ── Probes: what the data shows, for the findings ────────────────────────────

def _raw_ref(expression):
    """`AVG([Obj].[field])` -> ('AVG', '[Obj].[field]'), so a governed calc can be split by period."""
    m = re.fullmatch(r"\s*(SUM|AVG|MIN|MAX)\(\s*(\[[^\]]+\]\.\[[^\]]+\])\s*\)\s*", expression or "", re.I)
    return (m.group(1).upper(), m.group(2)) if m else (None, None)


def probes(org, prof):
    """Totals, the monthly trend and each dimension's earlier-vs-last-3-months change, as text for Claude."""
    sdm, date = prof["sdm"], prof["date"]
    measures = [{"calculatedFieldApiName": c["apiName"], "role": "measure", "alias": c["apiName"]}
                for c in prof["calc_measures"]][:8]
    if not measures:
        measures = [{"field": m["ref"], "aggregation": "avg" if m["aggregation"] == "Average" else "sum",
                     "alias": m["ref"].rpartition(".")[2]} for m in prof["measures"]][:8]
    out = []
    rows, err, _ = run_query(org, sdm, "semantic", {"sourceName": sdm, "fields": measures})
    out.append(f"Totals: {C.rows_preview(rows) if not err else 'error ' + err}")
    if date:
        q = {"sourceName": sdm, "fields": [{"calculation": f"DATETRUNC('month', {date})", "alias": "month"}] + measures,
             "sort": [{"alias": "month", "direction": "asc"}]}
        rows, err, _ = run_query(org, sdm, "semantic", q)
        out.append(f"Monthly trend: {C.rows_preview(rows, 30) if not err else 'error ' + err}")
    split = []
    for c in prof["calc_measures"][:8]:
        fn, ref = _raw_ref(c["expression"])
        if fn and date:
            split.append((c["apiName"], fn, ref))
    dims = [d for d in prof["dimensions"] if d["type"] not in ("Date", "DateTime")][:6]
    for d in dims:
        alias = d["ref"].rpartition(".")[2]
        if split:
            fields = [{"field": d["ref"], "alias": alias}]
            for api, fn, ref in split:
                fields.append({"calculation": f"{fn}(IF {date} < DATEADD('month', -3, TODAY()) THEN {ref} END)", "alias": f"{api}__before"})
                fields.append({"calculation": f"{fn}(IF {date} >= DATEADD('month', -3, TODAY()) THEN {ref} END)", "alias": f"{api}__last3m"})
        else:
            fields = [{"field": d["ref"], "alias": alias}] + measures
        rows, err, _ = run_query(org, sdm, "semantic", {"sourceName": sdm, "fields": fields, "limit": 50})
        out.append(f"By {d['label']} ({d['ref']}), earlier months vs last 3 months: "
                   f"{C.rows_preview(rows, 50) if not err else 'error ' + err}")
    return "\n".join(out)


# ── Claude writes the app ────────────────────────────────────────────────────

def page_name(app_name):
    return app_name


def author_prompt(prof, probe_text, story, ask, app_name, label, current=None, feedback=None, problems=None):
    fields = {
        "semantic_model": prof["sdm"],
        "dimensions": [{k: d[k] for k in ("ref", "label", "type", "description")} for d in prof["dimensions"]],
        "measures (raw)": prof["measures"],
        "governed_calc_measures": [{k: c[k] for k in ("apiName", "label", "dataType", "directionality")} for c in prof["calc_measures"]],
        "calc_dimensions": prof["calc_dimensions"],
        "governed_metrics": prof["metrics"],
        "date_to_trend_on": prof["date"],
        "entity_id_field": prof.get("entity"),
    }
    parts = [f"App name (spec `name`): {app_name}\nPage file: src/pages/{page_name(app_name)}.tsx "
             f"(default export function {page_name(app_name)})\nApp label: {label}",
             "Semantic model fields:\n" + json.dumps(fields, indent=1),
             "What the data shows (probe results; `__before` = earlier months, `__last3m` = last 3 months):\n" + probe_text]
    if story:
        parts.append("The demo's story (build the page around it):\n" + story)
    if ask:
        parts.append("What the SE asked for:\n" + ask)
    if current:
        parts.append("The current app (change it, keep what works):\n```json\n" + json.dumps(current) + "\n```")
    if feedback:
        parts.append("Change requested:\n" + feedback)
    if problems:
        parts.append("Your last version failed these checks. Fix every one:\n- " + "\n- ".join(problems))
    parts.append('Return one JSON object in a ```json fence: {"label": "...", "description": "the app\'s purpose in '
                 'one sentence (not its tech)", "summary": "2-3 sentences for the presenter: what the page leads with '
                 'and the drill path", "findings": ["..."], ' + ('"changes": "one or two sentences to the SE on what you changed '
                 '(or why you couldn\'t)", ' if feedback else '') + '"spec": {the whole src/app.spec.json object}, '
                 '"page": "the whole .tsx source"}' + (' When the change needs no new or changed queries, filters or '
                 'parameters, send "spec": "unchanged" instead of the object (the current spec is kept); the page is '
                 'always sent whole.' if current else ''))
    return "\n\n".join(parts)


def kit_from_findings(findings, kit):
    """The kit the server's build findings point to: a MODULE_NOT_AVAILABLE on one of this kit's modules means
    this org has the other kit. None when the findings say nothing about it."""
    # The message is JSON inside JSON, so the quotes around the module come escaped (\\\")
    missing = any(re.search(re.escape(m) + r'[\\"]*\s+is not in the platform vendor', findings)
                  for m in KITS[kit]["imports"])
    return next((name for name in KITS if name != kit), None) if missing else None


def _boundary_problems(page, kit="boundary"):
    """QueryBoundary / Query call their children (`children()`), so `<QueryBoundary …><Visual /></QueryBoundary>`
    passes the build check and then crashes in the org with "f is not a function". Children must be `{() => …}`.
    On the "query" kit, useQuery and QueryBoundary are rejected by the server, so they're flagged here first."""
    problems = []
    if kit == "query":
        if re.search(r"\buseQuery\s*\(", page):
            problems.append("useQuery: this org's kit rejects it (source-safety/no-data-hook). Read the query through "
                            '<Query id="…">{(q) => …}</Query> instead')
        if "QueryBoundary" in page:
            problems.append("QueryBoundary isn't in this org's kit: use <Query id=\"…\">{(q) => …}</Query>")
    elif re.search(r"<Query\b", page):
        problems.append("<Query> isn't in this org's kit: use useQuery + <QueryBoundary queryId=\"…\">{() => …}</QueryBoundary>")
    for m in re.finditer(r"<(?:QueryBoundary|Query)\b", page):
        depth, i = 0, m.end()
        while i < len(page):   # the end of the opening tag: a `>` outside any {…} (skeleton={<Skeleton />})
            ch = page[i]
            depth += (ch == "{") - (ch == "}")
            if ch == ">" and depth == 0:
                break
            i += 1
        if i >= len(page) or page[i - 1] == "/":
            continue
        if not re.match(r"\s*\{\s*\([^)]*\)\s*=>", page[i + 1:]):
            tag = m.group(0)[1:]
            qid = re.search(r"""(?:queryId|id)\s*=\s*['"]([^'"]+)['"]""", page[m.end():i])
            problems.append(f'<{tag} {qid.group(0) if qid else ""}>: its children must be a function, '
                            f'`{{(q) => <YourVisual />}}`. {tag} calls them once the data is ready; an element '
                            'there crashes the page in the org ("f is not a function")')
    return problems


def check_app(org, prof, spec, page, app_name, brand=False, kit=DEFAULT_KIT):
    """Every problem with Claude's app, or []: spec shape, page imports and ids, and each query's rows."""
    problems, notes = [], []
    if not isinstance(spec, dict) or not isinstance(spec.get("data"), dict):
        return ["spec must be an object with a `data` object"], notes
    if spec.get("name") != app_name:
        spec["name"] = app_name
    spec["specVersion"] = 1
    queries = spec["data"].get("queries") or []
    ids = [q.get("id") for q in queries]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        problems.append(f"duplicate query ids: {sorted(dup)}")
    filter_ids = [(f.get("filter") or {}).get("id") for f in spec["data"].get("filters") or []]
    for f in spec["data"].get("filters") or []:
        flt = f.get("filter") or {}
        if flt.get("sourceName") != prof["sdm"]:
            problems.append(f'filter {flt.get("id")}: sourceName must be "{prof["sdm"]}"')
        bad = set(flt) - {"id", "sourceName", "field", "filterType", "values", "value", "operator", "min", "max",
                          "isNull", "substring", "position", "start", "end", "unit", "amount", "default", "expression"}
        if bad:
            problems.append(f'filter {flt.get("id")}: unknown keys {sorted(bad)}')
        oq = ((f.get("options") or {}).get("options") or {}).get("queryId")
        if oq and oq not in ids:
            problems.append(f'filter {flt.get("id")}: options query "{oq}" is not in the spec')
    # Page: imports, default export, and every id it names
    for imp in re.findall(r"""import\s+[^'"]*?from\s+['"]([^'"]+)['"]""", page):
        if imp == "../components/SiteMap":
            problems.append('import "../components/SiteMap": AIO no longer ships a site map. If a map suits this app, '
                            'draw it yourself in the page (see "Your own visuals"), designed for this subject')
        elif imp == "../brand" and brand:
            continue   # src/brand.ts: the customer's logo and font, written by AIO
        elif imp.startswith("."):
            problems.append(f'import "{imp}": the page has no local imports; write its own components in the page')
        elif not imp.startswith(".") and imp not in ALLOWED_IMPORTS | KITS[kit]["imports"]:
            problems.append(f'import "{imp}" is not in the reference list')
    if not re.search(rf"export\s+default\s+function\s+{re.escape(page_name(app_name))}\b", page):
        problems.append(f"the page must `export default function {page_name(app_name)}`")
    for prop, pool, what in (("queryId", ids, "query"), ("trendQueryId", ids, "query"), ("filterId", filter_ids, "filter"),
                             ("optionsId", ids, "query")):
        for ref in re.findall(rf"""\b{prop}\s*[=:]\s*\{{?\s*['"]([^'"]+)['"]""", page):
            if ref not in pool:
                problems.append(f'page uses {prop} "{ref}" but the spec has no {what} with that id')
    for ref in re.findall(r"""<Query\s[^>]*?\bid\s*=\s*\{?\s*['"]([^'"]+)['"]""", page):
        if ref not in ids:
            problems.append(f'page uses <Query id="{ref}"> but the spec has no query with that id')
    problems += _boundary_problems(page, kit)
    problems += _required_prop_problems(page, queries)
    if "fetch(" in page or "dangerouslySetInnerHTML" in page:
        problems.append("the page must not call fetch or set raw HTML")
    # Queries: each must run and return rows
    used = set(re.findall(r"""(?:queryId|trendQueryId|optionsId)\s*[=:]\s*\{?\s*['"]([^'"]+)['"]""", page))
    used |= set(re.findall(r"""<Query\s[^>]*?\bid\s*=\s*\{?\s*['"]([^'"]+)['"]""", page))
    first_rows = {}
    for q in queries:
        inner = (q.get("query") or {}).get("query") or {}
        kind = (q.get("query") or {}).get("kind")
        if kind not in ("semantic", "metric"):
            problems.append(f'query {q.get("id")}: kind must be "semantic" or "metric"')
            continue
        if inner.get("sourceName") != prof["sdm"]:
            problems.append(f'query {q.get("id")}: sourceName must be "{prof["sdm"]}" (the semantic model)')
            continue
        if kind == "metric" and inner.get("sort"):
            problems.append(f'query {q.get("id")}: a metric query cannot sort')
        rows, err, qnotes = run_query(org, prof["sdm"], kind, inner)
        notes += [f'{q.get("id")}: {n}' for n in qnotes]
        if err:
            problems.append(f'query {q.get("id")} failed: {err}')
        elif not rows:
            problems.append(f'query {q.get("id")} returns no rows')
        else:
            q["_rows"] = len(rows)
            first_rows[q.get("id")] = rows
        if q.get("id") not in used and q.get("id") not in [((f.get("options") or {}).get("options") or {}).get("queryId")
                                                           for f in spec["data"].get("filters") or []]:
            notes.append(f'{q.get("id")}: in the spec but not used on the page')
    for q in queries:
        q.pop("_rows", None)
    problems += _kpi_format_problems(page, first_rows)
    return problems, notes


def _jsx_tags(page, name):
    """The attribute text of every <name …> tag, read with brace depth (attributes hold `=>`)."""
    out, i = [], 0
    while True:
        i = page.find(f"<{name}", i)
        if i < 0:
            return out
        j, depth = i + len(name) + 1, 0
        if j < len(page) and (page[j].isalnum() or page[j] == "_"):   # <KpiTileShell: another component
            i = j
            continue
        while j < len(page):
            c = page[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            elif c == ">" and depth == 0:
                break
            j += 1
        out.append(page[i + len(name) + 1:j])
        i = j


# Props a kit component reads without a default: leaving one out passes the server's build check and then
# fails in the org ("Cannot read properties of undefined (reading 'map')" for a DataTable with no measures, SNHU)
REQUIRED_PROPS = {"DataTable": ("queryId", "entity", "measures")}


def _required_prop_problems(page, queries):
    aliases = {q.get("id"): {f.get("alias") for f in ((q.get("query") or {}).get("query") or {}).get("fields") or []}
               for q in queries}
    problems = []
    for comp, props in REQUIRED_PROPS.items():
        for attrs in _jsx_tags(page, comp):
            qid = re.search(r"""\bqueryId\s*=\s*\{?\s*['"]([^'"]+)['"]""", attrs)
            missing = [pr for pr in props if not re.search(rf"\b{pr}\s*=", attrs)]
            if missing:
                problems.append(f'<{comp} queryId="{qid.group(1) if qid else "?"}">: missing {", ".join(missing)} '
                                f'(required: {", ".join(props)}); without them the page fails to render in the org')
                continue
            known = aliases.get(qid.group(1)) if qid else None
            m = re.search(r"""\bmeasures\s*=\s*\{\s*\[(.*?)\]\s*\}""", attrs, re.S)
            named = re.findall(r"""(?:field\s*:\s*)?['"]([^'"]+)['"]""", re.sub(r"""label\s*:\s*['"][^'"]*['"]""", "", m.group(1))) if m else []
            ent = re.search(r"""\bentity\s*=\s*\{?\s*['"]([^'"]+)['"]""", attrs)
            for alias in ([ent.group(1)] if ent else []) + named:
                if known and alias not in known:
                    problems.append(f'<{comp} queryId="{qid.group(1)}">: "{alias}" is not a field alias of that query '
                                    f'({", ".join(sorted(a for a in known if a))})')
    return problems


def _kpi_format_problems(page, results):
    """A KpiTile showing a 0-1 rate needs its own format: the semantic engine doesn't always mark a Percentage calc
    as percent in the result, and the tile then shows 0.86 (VV, 2026-12-07)."""
    problems = []
    for attrs in _jsx_tags(page, "KpiTile"):
        m = re.search(r"""\bqueryId\s*=\s*\{?\s*['"]([^'"]+)['"]""", attrs)
        if not m or re.search(r"\bformat\s*=", attrs) or m.group(1) not in results:
            continue
        rows = results[m.group(1)]
        nums = [v for v in (rows[0] if len(rows) == 1 and isinstance(rows[0], dict) else {}).values()
                if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if nums and all(0 <= v <= 1 for v in nums) and any(0 < v < 1 for v in nums):
            problems.append(f'KpiTile "{m.group(1)}" shows a 0-1 rate ({nums[0]:.2f}) with no format, so it reads '
                            f'"{nums[0]:.2f}": add format={{(v) => `${{(v * 100).toFixed(1)}}%`}}')
    return problems


def author(org, prof, slug, app_name, label, story, ask, current=None, feedback=None, brand=False, kit=DEFAULT_KIT):
    """Claude writes (or revises) the app; AIO re-asks with the problems until every check passes."""
    system = (C.read_asset("next_reference.md").replace("{APP_NAME}", app_name).replace("{PAGE}", page_name(app_name))
              .replace("{APP_LABEL}", label).replace("{KIT_IMPORTS}", KITS[kit]["import_lines"])
              .replace("{KIT_DATA}", KITS[kit]["data"])
              + "\n\nYou are writing a Tableau Next data app for a Salesforce solution engineer's live demo. Use only "
                "the fields listed, by their exact refs and apiNames. Every number in a headline must come from the "
                "probe results.")
    C.step("probe", "reading what the data shows")
    probe_text = probes(org, prof)
    C.step("probe", "done")
    problems = None
    for attempt in range(1, MAX_AUTHOR_TRIES + 1):
        C.step("author", f"Claude is writing the app (try {attempt} of {MAX_AUTHOR_TRIES})")
        out = C.ask_claude(system, C.with_context(slug, author_prompt(prof, probe_text, story, ask, app_name, label, current,
                                                                     feedback, problems)),
                           os.path.join(C.app_dir(slug), "data_app_next_claude.txt"))
        spec, page = out.get("spec"), out.get("page") or ""
        if current and spec in (None, "unchanged"):   # a restyle: the queries stay as they are
            spec = out["spec"] = current["spec"]
        C.step("check", "running every query against the semantic model")
        problems, notes = check_app(org, prof, spec, page, app_name, brand, kit)
        for n in notes:
            print(f"  note: {n}", flush=True)
        if not problems:
            C.step("author", "done")
            C.step("check", "done")
            return out
        print(f"  {len(problems)} problem(s):", flush=True)
        for p in problems:
            print(f"   - {p}", flush=True)
    raise SystemExit("Claude's app still fails the checks after 3 tries (listed above). Try again, or simplify the request.")


# ── Draft, publish, deploy ────────────────────────────────────────────────────

def app_name_for(slug):
    """A valid DeveloperName: a letter first, letters/digits/single underscores, no trailing _, 40 chars max."""
    name = "AIO_" + re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9]+", "_", slug)).strip("_")
    return name[:40].rstrip("_")


def dashboard_name(cp):
    """The deployed AnalyticsDashboard's name. The server adds a hash to the name it's given (and cuts the
    name to fit), e.g. AIO_legal_ma -> AIO_legal_m_41e7dace9c6f751e036d2982, and scaffolds its starter page,
    src/app.tsx's import and the URL under that name. Drafts from before that have no deployed_name."""
    return cp.get("deployed_name") or cp["app_name"]


def write_draft(client, cp, app):
    """Create the draft on the first build, then write the spec and page as one new revision. Drafts expire some
    time after publishing ("No data app draft …"): a revise then starts a new draft under the same app name,
    which publishes over the deployed app."""
    if cp.get("app_id"):
        try:
            info = mcp_call(client, "read_data_app_file", {"appId": cp["app_id"]})
            cp["revision"] = int(info.get("revision") or (info.get("dataApp") or {}).get("revision") or cp.get("revision", 1))
            if (info.get("dataApp") or {}).get("name"):
                cp["deployed_name"] = info["dataApp"]["name"]
        except MCPError as e:
            if "No data app draft" not in str(e) and "NOT_FOUND" not in str(e):
                raise
            print(f"  the draft {cp['app_id']} has expired, starting a new draft of {cp['app_name']}", flush=True)
            cp.pop("app_id", None)
    if not cp.get("app_id"):
        # A name another app already has gets the smallest free number (Overview -> Overview2)
        base = cp["app_name"]
        for n in range(1, 6):
            try:
                res = mcp_call(client, "create_data_app", {"name": cp["app_name"], "label": app["label"],
                                                           "sdm": cp["sdm"], "description": app["description"]})
                break
            except MCPError as e:
                if n == 5 or not re.search(r"exist|duplicate|taken|in use", str(e), re.I):
                    raise SystemExit(f"Couldn't create the data app: {e}")
                cp["app_name"] = f"{base[:38]}{n + 1}"
                print(f"  {base} is taken, using {cp['app_name']}", flush=True)
        if cp["app_name"] != base:
            app["page"] = re.sub(rf"\bfunction\s+{re.escape(base)}\b", f"function {cp['app_name']}", app["page"])
        da = res.get("dataApp") or {}
        cp["app_id"], cp["revision"] = da["appId"], int(da.get("revision", 1))
        cp["deployed_name"] = da.get("name") or cp["app_name"]
        print(f"  created draft {cp['app_id']} ({cp['deployed_name']})", flush=True)
    # The starter's src/app.tsx imports its page by the deployed name: write ours there, or the app
    # shows the empty starter (the page written as AIO_legal_ma.tsx was never imported).
    page_path = f"src/pages/{dashboard_name(cp)}.tsx"
    spec = dict(app["spec"], name=dashboard_name(cp), label=app["label"])
    res = mcp_call(client, "edit_data_app", {"appId": cp["app_id"], "baseRevision": cp["revision"], "operations": [
        {"op": "write_file", "path": "src/app.spec.json", "content": json.dumps(spec, indent=2) + "\n"},
        {"op": "write_file", "path": page_path, "content": app["page"]}]
        + ([{"op": "write_file", "path": "src/brand.ts", "content": C.brand_module(cp["brand"], cp["slug"])}]
           if cp.get("brand") else [])})
    cp["revision"] = int((res.get("dataApp") or {}).get("revision", cp["revision"] + 1))
    print(f"  wrote revision {cp['revision']}", flush=True)


def publish(client, cp):
    """Publish the latest revision; returns (ok, build findings text)."""
    for _ in range(4):
        try:
            res = mcp_call(client, "publish_data_app", {"appId": cp["app_id"], "revision": cp["revision"],
                                                        "analyticsWorkspaceId": cp["workspace_id"]})
        except MCPError as e:
            text = str(e)
            if "BUILD_PENDING" in text:
                time.sleep(20)
                continue
            if "BUILD_FAILED" in text or "findings" in text:
                return False, text[:4000]
            raise SystemExit(f"Publish failed: {text[:800]}")
        build = res.get("build") or {}
        if build.get("ok") is False:
            return False, json.dumps(build)[:4000]
        cp["job_id"] = res.get("jobId")
        if res.get("url"):
            cp["url"] = res["url"]
        return True, ""
    raise SystemExit("The server is still building the app after several minutes. Run Build again to retry the publish.")


def wait_deploy(client, cp, budget=600):
    start = time.time()
    while time.time() - start < budget:
        st = mcp_call(client, "get_data_app_deploy_status", {"jobId": cp["job_id"]})
        status = st.get("status")
        if status == "succeeded":
            if st.get("url", "").startswith("http"):
                cp["url"] = st["url"]
            return
        if status == "failed":
            raise SystemExit(f"Deploy failed: {json.dumps(st)[:800]}")
        print(f"  deploy {status}…", flush=True)
        time.sleep(15)
    raise SystemExit("Deploy still running after 10 minutes. Check the workspace in a few minutes.")


def build(profile, sdm, workspace, slug=None, ask="", feedback="", repackage=False, brand=None):
    """Write (or revise), check, publish and deploy a Tableau Next data app. Prints `[step]` lines.
    repackage=True republishes the recorded app as it is (picks up newer AIO components), no Claude call.
    brand: the customer's website ("" = the story research's colors) to build the app in their brand; it is kept
    for later revisions."""
    org = org_for(profile)
    demo_slug, demo_cp = C.demo_for_source("next", sdm)
    slug = slug or demo_slug or C.slugify(sdm)
    cp = C.load_cp(slug, "next")
    if cp.get("sdm") and cp["sdm"] != sdm:
        if not ((demo_cp or {}).get("data_app_scenario") or demo_slug == slug):
            raise SystemExit(f"demos/{slug} already has a data app on {cp['sdm']}. Pick another name.")
        cp.pop("app_id", None)   # the demo's data was rebuilt or reloaded onto a new model: same app, new model
    C.step("source", f"reading {sdm}")
    require_data_app_tools(org)
    prof = model_profile(org, sdm)
    ws = [w for w in sources(profile)["workspaces"] if workspace in (w["name"], w["id"])]
    if not ws:
        raise SystemExit(f"Workspace {workspace} not found in {org.label}.")
    company = (demo_cp or {}).get("company", "")
    cp.update({"profile": profile, "sdm": sdm, "workspace": ws[0]["name"], "workspace_id": ws[0]["id"],
               "demo": demo_slug or "", "instance": org.instance, "slug": slug})
    if brand is not None:
        sc = (demo_cp or {}).get("story_config") or {}
        cp["brand"] = C.customer_brand(slug, company, brand, fallback=sc.get("brand_colors") or sc.get("brand"))
    ask = "\n\n".join(x for x in (ask, C.brand_brief(cp.get("brand"), "next", slug)) if x)
    cp.setdefault("app_name", app_name_for(slug))
    label = cp.get("label") or (f"{company} Data App" if company else f"{prof['label']} Data App")
    C.save_cp(slug, "next", cp)
    C.step("source", "done")

    current, drafted = None, False
    if feedback and cp.get("app"):
        current = {"spec": cp["app"]["spec"], "page": cp["app"]["page"]}
    if repackage:
        if not cp.get("app"):
            raise SystemExit(f"No Tableau Next data app recorded in demos/{slug} to republish.")
        app = dict(cp["app"])
    else:
        app = C.pending_change(cp, feedback)
        drafted = bool(app) and C.pending_drafted(cp)
        if app:
            print("  publishing the change Claude already wrote for this request (its publish failed last time)", flush=True)
        else:
            app = author(org, prof, slug, cp["app_name"], label, C.story_brief(demo_cp), ask, current, feedback or None,
                         bool(cp.get("brand")), cp.get("kit", DEFAULT_KIT))
            if feedback:
                C.keep_pending(cp, feedback, app)
                C.save_cp(slug, "next", cp)
    cp["label"] = app.get("label") or label
    app["label"] = cp["label"]
    app.setdefault("description", f"{prof['label']} data app")

    client = mcp_for(org)
    attempt, switched, first = 0, False, True
    while True:
        C.step("draft", "writing the app")
        write_draft(client, cp, app)
        if first and not repackage and not drafted:
            C.push_history(cp)
        first = False
        cp["app"] = {k: app[k] for k in ("spec", "page", "summary", "findings", "changes") if k in app}
        C.save_cp(slug, "next", cp)
        C.step("draft", "done")
        C.step("publish", f"building revision {cp['revision']} on the server")
        ok, findings = publish(client, cp)
        if ok:
            break
        print(f"  build check failed:\n{findings[:2000]}", flush=True)
        other = None if switched else kit_from_findings(findings, cp.get("kit", DEFAULT_KIT))
        if other:   # this org has the other UI kit: rewrite for it, without using up a fix
            switched, cp["kit"] = True, other
            C.save_cp(slug, "next", cp)
            print(f"  this org's UI kit reads queries the {other} way; rewriting the page's own visuals for it", flush=True)
        elif attempt == MAX_PUBLISH_FIXES:
            raise SystemExit("The server's build check still fails after 2 fixes (findings above).")
        else:
            attempt += 1
        C.step("author", "Claude is fixing the build findings")
        app = author(org, prof, slug, cp["app_name"], cp["label"], C.story_brief(demo_cp), ask,
                     {"spec": app["spec"], "page": app["page"]}, "Fix these build-check findings from the server:\n" + findings,
                     bool(cp.get("brand")), cp.get("kit", DEFAULT_KIT))
        app["label"] = cp["label"]
        app.setdefault("description", f"{prof['label']} data app")
    cp.pop("pending", None)
    C.save_cp(slug, "next", cp)
    C.step("publish", "done")
    C.step("deploy", "deploying to the workspace")
    wait_deploy(client, cp)
    C.step("deploy", "done")

    C.step("verify", "checking the workspace")
    url = cp.get("url") or f"/tableau/dataApp/{dashboard_name(cp)}"
    cp["url"] = url if url.startswith("http") else org.instance.replace(".my.salesforce.com", ".lightning.force.com") + url
    r = rest(org, "GET", f"v66.0/tableau/workspaces/{cp['workspace']}/assets", params={"limit": 200})
    assets = r.json().get("workspaceAssets", []) if r.ok else []
    found = [a for a in assets if a.get("name") == dashboard_name(cp)]
    if found:
        cp["asset_id"] = found[0].get("assetId")
    cp.setdefault("created", [])
    if dashboard_name(cp) not in cp["created"]:
        cp["created"].append(dashboard_name(cp))
    cp["published"] = time.strftime("%Y-%m-%d %H:%M")
    C.save_cp(slug, "next", cp)
    C.step("verify", "done" if found else "app not listed in the workspace yet (it can lag a minute)")
    try:   # a picture for the Web UI: nothing outside the org can render a Next app
        C.step("verify", "taking a picture of the app")
        from dataapps.snapshot import next_snapshot
        cp["image"] = next_snapshot(slug)
    except (SystemExit, Exception) as ex:   # the app is live either way
        print(f"(No picture of the app: {ex})", flush=True)
    print(f"\nRESULT {json.dumps({'slug': slug, 'url': cp['url'], 'app': cp['app_name'], 'revision': cp['revision'], 'summary': app.get('summary', '')})}")
    return cp


def remove(slug):
    """Delete the data app this slug created (its AnalyticsDashboard record). Nothing else is touched."""
    cp = C.load_cp(slug, "next")
    if not cp.get("app_name"):
        raise SystemExit(f"No Tableau Next data app recorded in demos/{slug}.")
    org = org_for(cp["profile"])
    r = rest(org, "DELETE", f"v66.0/tableau/dashboards/{dashboard_name(cp)}")
    if r.status_code not in (200, 204, 404):
        raise SystemExit(f"Couldn't delete {dashboard_name(cp)}: {r.status_code} {r.text[:300]}")
    print(f"Deleted data app {dashboard_name(cp)}" + (" (already gone)" if r.status_code == 404 else ""))
    os.remove(C.cp_path(slug, "next"))
