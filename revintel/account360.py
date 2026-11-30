"""Account 360: a CRM Analytics dashboard for the Account record page, on the org's real Rev Intel data.

    python3 -m revintel <demo> account360 --plan     # run every query for one account and print it; writes nothing
    python3 -m revintel <demo> account360            # create or update the dashboard (its own app; datasets untouched)

Reads only the datasets Revenue Insights and EAM already sync (AD_Accounts, Opportunity2, OpptyProduct2,
Activity2), so it needs no recipe, Data Sync or dataset change. Panels:
  - header: type, industry, employees, owner, days since activity
  - Revenue: Closed Won in the last 12 months vs the 12 before, the monthly trend, won by product
  - Open Pipeline: open amount and deals, open pipeline by product, neglected deals (no activity 30+ days)
  - Engagement & Renewal: EAM engagement score, the next open renewal, products dropped at renewal (the
    story), activities completed / open / overdue
One account at a time: an account selector step (AD_Accounts, single required) drives every query. On the
Account page the page filters AD_Accounts to the record, so the selector holds just that account. In
Analytics Studio you pick one. The dashboard is updated in place on every run (PATCH, playbook §3).
"""

import json
import os

from revintel.config import C, OUT, opt
from revintel import apply as A

APP_LABEL = "AIO Account Insights"
LABEL = "Account 360"
SEL = "account_1"                                          # the selector step
ACCT = '{{cell(%s.selection, 0, "Name").asString()}}' % SEL   # the selected account's name
NAVY, MUTED, RED, GREEN, AMBER, BLUE = "#032D60", "#5C6F82", "#BA0517", "#2E844A", "#A96404", "#0B5CAB"
CARD = {"backgroundColor": "#FFFFFF", "borderColor": "#DDDBDA", "borderEdges": ["all"], "borderRadius": 12, "borderWidth": 1}

# Money as "$4.7M" / "$483K" (the number widget can't prefix, so the queries format it)
MONEY = ('(case when {x} >= 1000000 then "$" + number_to_string({x} / 1000000, "#,##0.0") + "M" '
         'when {x} >= 1000 then "$" + number_to_string({x} / 1000, "#,##0") + "K" '
         'else "$" + number_to_string({x}, "#,##0") end)')
CLOSE_DAYS = "date_diff(\"day\", toDate('CloseDate_sec_epoch'), now())"


def _money(x):
    return MONEY.format(x=x)


M_REVENUE, M_SUM_AMOUNT, M_AMOUNT = _money("'Revenue'"), _money("sum('Amount')"), _money("'Amount'")


def queries(acct=ACCT):
    """Step name -> SAQL. `acct` is the binding (or a literal account name for --plan)."""
    a = acct.replace('"', '\\"') if acct != ACCT else acct
    won = f'q = load "Opportunity2";\nq = filter q by \'Account.Name\' == "{a}" && \'IsWon\' == "true";\n'
    opp_open = f'q = load "Opportunity2";\nq = filter q by \'Account.Name\' == "{a}" && \'IsClosed\' == "false";\n'
    lines = f'q = load "OpptyProduct2";\nq = filter q by \'Opportunity.Account.Name\' == "{a}";\n'
    return {
        "header_1": (f'q = load "AD_Accounts";\nq = filter q by \'Name\' == "{a}";\n'
                     "q = foreach q generate 'Name' as 'Name', 'Type' as 'Type', 'Industry' as 'Industry', "
                     "'NumberOfEmployees' as 'Employees', 'Owner.Name' as 'Owner', "
                     "'DaysSinceLastActivity' as 'DaysSince', 'Engagement.Score' as 'Engagement';\nq = limit q 1;"),
        # Last 12 months vs the 12 before: bucket each won deal, then pivot the two buckets into one row
        "revenue_kpi_1": (won + f"q = foreach q generate (case when {CLOSE_DAYS} <= 365 then \"cur\" "
                          f"when {CLOSE_DAYS} <= 730 then \"prev\" else \"old\" end) as 'Bucket', 'Amount' as 'Amount';\n"
                          "q = group q by 'Bucket';\nq = foreach q generate 'Bucket' as 'Bucket', sum('Amount') as 'Amount';\n"
                          "c = filter q by 'Bucket' == \"cur\";\np = filter q by 'Bucket' == \"prev\";\n"
                          "r = cogroup c by all full, p by all;\n"
                          "r = foreach r generate coalesce(sum(c.'Amount'), 0) as 'Revenue', coalesce(sum(p.'Amount'), 0) as 'Prior';\n"
                          f"r = foreach r generate 'Revenue' as 'Revenue', 'Prior' as 'Prior', {M_REVENUE} as 'RevenueText', "
                          "(case when 'Prior' > 0 then ('Revenue' - 'Prior') / 'Prior' * 100 else 0 end) as 'ChangePct';\n"
                          "r = foreach r generate 'RevenueText' as 'RevenueText', "
                          "(case when 'Prior' == 0 then \"No won revenue in the prior 12 months\" "
                          "when 'ChangePct' >= 0 then \"▲ \" + number_to_string('ChangePct', \"0\") + \"% vs prior 12 months\" "
                          "else \"▼ \" + number_to_string(abs('ChangePct'), \"0\") + \"% vs prior 12 months\" end) as 'ChangeText';"),
        "revenue_trend_1": (won + "q = filter q by date('CloseDate_Year', 'CloseDate_Month', 'CloseDate_Day') in [\"24 months ago\"..\"current day\"];\n"
                            "q = group q by ('CloseDate_Year', 'CloseDate_Quarter');\n"
                            "q = foreach q generate 'CloseDate_Year' + \" Q\" + 'CloseDate_Quarter' as 'Quarter', sum('Amount') as 'Won';\n"
                            "q = order q by 'Quarter' asc;"),
        "revenue_products_1": (lines + "q = filter q by 'Opportunity.IsWon' == \"true\" && 'TotalPrice' > 0;\n"
                               "q = filter q by date('Opportunity.CloseDate_Year', 'Opportunity.CloseDate_Month', 'Opportunity.CloseDate_Day') in [\"12 months ago\"..\"current day\"];\n"
                               "q = group q by 'Product.Name';\nq = foreach q generate 'Product.Name' as 'Product', sum('TotalPrice') as 'Won';\n"
                               "q = order q by 'Won' desc;"),
        "pipeline_kpi_1": (opp_open + "q = group q by all;\n"
                           f"q = foreach q generate {M_SUM_AMOUNT} as 'PipelineText', "
                           "number_to_string(count(), \"0\") + (case when count() == 1 then \" open deal\" else \" open deals\" end) as 'DealsText';"),
        "pipeline_products_1": (lines + "q = filter q by 'Opportunity.IsClosed' == \"false\" && 'TotalPrice' > 0;\n"
                                "q = group q by 'Product.Name';\nq = foreach q generate 'Product.Name' as 'Product', sum('TotalPrice') as 'Open';\n"
                                "q = order q by 'Open' desc;"),
        "neglected_1": (opp_open + "q = filter q by 'DaysSinceLastActivity' >= 30;\n"
                        "q = foreach q generate 'Name' as 'Opportunity', 'StageName' as 'Stage', 'Amount' as 'Amount', "
                        "'CloseDate' as 'Close Date', 'DaysSinceLastActivity' as 'Days Idle';\nq = order q by 'Days Idle' desc;\nq = limit q 10;"),
        "renewal_1": (opp_open + "q = filter q by 'OppRecordType.Name' == \"Renewal\";\n"
                      f"q = foreach q generate 'Name' as 'Renewal', 'StageName' as 'Stage', {M_AMOUNT} as 'AmountText', "
                      "'CloseDate' as 'Close';\nq = order q by 'Close' asc;\nq = limit q 1;"),
        "dropped_1": (lines + "q = filter q by 'Description' matches \"Dropped at renewal\";\n"
                      "q = foreach q generate 'Product.Name' as 'Product', 'Opportunity.CloseDate' as 'Renewal Date', 'Description' as 'Detail';\n"
                      "q = order q by 'Renewal Date' desc;\nq = limit q 5;"),
        "activity_1": (f'q = load "Activity2";\nq = filter q by \'Account.Name\' == "{a}";\n'
                       "q = foreach q generate (case when 'IsOverdue' == \"true\" then \"Overdue\" "
                       "when 'Status' == \"Completed\" then \"Completed\" else \"Open\" end) as 'Status';\n"
                       "q = group q by 'Status';\nq = foreach q generate 'Status' as 'Status', count() as 'Activities';"),
    }


def _saql_step(query, label):
    return {"type": "saql", "label": label, "query": query, "broadcastFacet": False, "receiveFacetSource": {"mode": "none", "steps": []},
            "selectMode": "none", "useGlobal": True, "numbers": [], "strings": [], "groups": [],
            "visualizationParameters": {"options": {}}}


def _text(runs, values=None):
    """A text widget: runs = [(text, color, size, bold)], [Field] tokens resolve from `values`."""
    rich = []
    for t, color, size, bold in runs:
        attrs = {"color": color, "size": size}
        if bold:
            attrs["bold"] = True
        rich += [{"attributes": attrs, "insert": t}, {"attributes": {"align": "left"}, "insert": "\n"}]
    return {"type": "text", "parameters": {"content": {"richTextContent": rich, "values": values or {}},
                                           "interactions": [], "showActionMenu": False}}


def _val(step, field):
    return {"field": field, "sourceType": "result", "step": step}


def _chart(step, viz, title, color=BLUE, **extra):
    p = {"step": step, "visualizationType": viz, "exploreLink": False, "showActionMenu": False,
         "title": {"label": title, "align": "left", "fontSize": 13, "subtitleLabel": "", "subtitleFontSize": 11},
         "legend": {"show": False, "showHeader": False, "position": "right-top", "inside": False, "descOrder": False, "customSize": "auto"},
         "theme": "wave", "applyConditionalFormatting": True, "highColor": color, "lowColor": color, "showValues": True,
         "autoFitMode": "keepLabels", "axisMode": "sync"}
    p.update(extra)
    return {"type": "chart", "parameters": p}


def _table(step, columns):
    """A table in the shape this org's Revenue Insights tables use (no title: tables don't take one)."""
    return {"type": "table", "parameters": {
        "step": step, "columns": columns, "mode": "fittocontainer", "exploreLink": False, "showActionMenu": False,
        "showRowIndexColumn": False, "pivoted": False, "totals": False, "numberOfLines": 2, "verticalPadding": 4,
        "borderColor": "#FFFFFF", "borderWidth": 1, "innerMajorBorderColor": "#F3F3F3", "innerMinorBorderColor": "#F3F3F3",
        "cell": {"backgroundColor": "#FFFFFF", "fontColor": NAVY, "fontSize": 12, "textWrap": True},
        "header": {"backgroundColor": "#FFFFFF", "fontColor": MUTED, "fontSize": 11, "textWrap": False},
        "columnProperties": {}, "customBulkActions": [], "interactions": []}}


def state():
    q = queries()
    steps = {SEL: {"type": "aggregateflex", "label": "Account", "datasets": [{"name": "AD_Accounts"}],
                   "query": {"query": json.dumps({"measures": [["count", "*"]], "groups": ["Name"]}), "version": -1.0},
                   "selectMode": "singlerequired", "useGlobal": True, "broadcastFacet": False,
                   "receiveFacetSource": {"mode": "none", "steps": []}, "isGlobal": False, "visualizationParameters": {"options": {}}}}
    for name, saql in q.items():
        steps[name] = _saql_step(saql, name.rsplit("_", 1)[0].replace("_", " ").title())
    h = "header_1"
    widgets = {
        "account_select": {"type": "listselector", "parameters": {"step": SEL, "title": "Account", "displayMode": "filter", "instant": True,
                                                                  "compact": False, "exploreLink": False, "showActionMenu": False,
                                                                  "filterStyle": {"titleColor": MUTED, "valueColor": NAVY}}},
        "hdr_name": _text([("[Name]", NAVY, "22px", True)], {"Name": _val(h, "Name")}),
        "hdr_facts": _text([("Type: [Type]   ·   Industry: [Industry]   ·   Employees: [Employees]   ·   Owner: [Owner]   ·   "
                             "Days since activity: [DaysSince]", MUTED, "13px", False)],
                           {k: _val(h, k) for k in ("Type", "Industry", "Employees", "Owner", "DaysSince")}),
        # Revenue
        "rev_title": _text([("Revenue", NAVY, "16px", True)]),
        "rev_value": _text([("[RevenueText]", NAVY, "34px", True), ("[ChangeText]", MUTED, "13px", False),
                            ("Closed Won, last 12 months", MUTED, "12px", False)],
                           {"RevenueText": _val("revenue_kpi_1", "RevenueText"), "ChangeText": _val("revenue_kpi_1", "ChangeText")}),
        "rev_trend": _chart("revenue_trend_1", "column", "Won by quarter (last 24 months)", BLUE),
        "rev_products": _chart("revenue_products_1", "hbar", "Won by product (12 months)", BLUE),
        # Pipeline
        "pipe_title": _text([("Open Pipeline", NAVY, "16px", True)]),
        "pipe_value": _text([("[PipelineText]", NAVY, "34px", True), ("[DealsText]", MUTED, "13px", False)],
                            {"PipelineText": _val("pipeline_kpi_1", "PipelineText"), "DealsText": _val("pipeline_kpi_1", "DealsText")}),
        "pipe_products": _chart("pipeline_products_1", "hbar", "Open pipeline by product", BLUE),
        "pipe_neglected_title": _text([("Neglected deals (no activity in 30+ days)", NAVY, "13px", True)]),
        "pipe_neglected": _table("neglected_1", ["Opportunity", "Stage", "Amount", "Days Idle"]),
        # Engagement & renewal
        "eng_title": _text([("Engagement & Renewal", NAVY, "16px", True)]),
        "eng_value": _text([("[Engagement]", NAVY, "34px", True), ("Engagement score (Einstein Account Management)", MUTED, "12px", False)],
                           {"Engagement": _val(h, "Engagement")}),
        "renewal": _text([("Next renewal", MUTED, "12px", True), ("[Renewal]", NAVY, "14px", True),
                          ("[Stage]  ·  [AmountText]  ·  closes [Close]", MUTED, "13px", False)],
                         {k: _val("renewal_1", k) for k in ("Renewal", "Stage", "AmountText", "Close")}),
        "dropped_title": _text([("Products dropped at renewal", NAVY, "13px", True)]),
        "dropped": _table("dropped_1", ["Product", "Renewal Date", "Detail"]),
        "activity": _chart("activity_1", "hbar", "Activities", GREEN),
    }
    L = []

    def place(name, row, col, rowspan, colspan, card=True):
        e = {"name": name, "row": row, "column": col, "rowspan": rowspan, "colspan": colspan}
        e["widgetStyle"] = dict(CARD) if card else {"backgroundColor": "#F3F3F3", "borderColor": "#F3F3F3", "borderEdges": [], "borderRadius": 0, "borderWidth": 0}
        L.append(e)
    place("hdr_name", 0, 0, 3, 34, card=False)
    place("account_select", 0, 34, 4, 14, card=False)
    place("hdr_facts", 3, 0, 2, 34, card=False)
    for i, (t, v, a, b) in enumerate((("rev_title", "rev_value", "rev_trend", "rev_products"),
                                      ("pipe_title", "pipe_value", "pipe_products", "pipe_neglected"),
                                      ("eng_title", "eng_value", "renewal", "dropped"))):
        c = i * 16
        place(t, 6, c, 2, 15)
        place(v, 8, c, 7, 15)
        place(a, 15, c, 14, 15)
        if b + "_title" in widgets:   # tables: their own heading above
            place(b + "_title", 29, c, 2, 15)
            place(b, 31, c, 12, 15)
        else:
            place(b, 29, c, 14, 15)
    place("activity", 43, 32, 10, 15)
    return {"steps": steps, "widgets": widgets, "filters": [], "dataSourceLinksInfo": {"enableAutomaticLinking": False, "links": []},
            "widgetStyle": {"backgroundColor": "#F3F3F3", "borderColor": "#E5E5E5", "borderEdges": [], "borderRadius": 0, "borderWidth": 1},
            "layouts": [],
            "gridLayouts": [{"name": "Default", "numColumns": 48, "rowHeight": "fine", "selectors": [], "version": 1,
                             "style": {"alignmentX": "left", "alignmentY": "top", "backgroundColor": "#F3F3F3", "cellSpacingX": 8,
                                       "cellSpacingY": 8, "fit": "original", "gutterColor": "#F3F3F3"},
                             "pages": [{"label": "Account 360", "name": "account_360", "navigationHidden": False, "widgets": L}]}]}


def _resolve(saql):
    """Dataset names -> '<id>/<versionId>' so /wave/query runs a step's SAQL outside a dashboard."""
    for name in ("AD_Accounts", "Opportunity2", "OpptyProduct2", "Activity2"):
        if f'load "{name}"' in saql:
            d = A.rest(f"/services/data/v62.0/wave/datasets/{name}")
            saql = saql.replace(f'load "{name}"', f'load "{d["id"]}/{d["currentVersionId"]}"')
    return saql


def check(account):
    """Run every panel query for one account; returns {step: rows} and raises on a query error."""
    out = {}
    for name, saql in queries(account).items():
        r = A.rest("/services/data/v62.0/wave/query", "POST", {"query": _resolve(saql)})
        if not isinstance(r, dict) or "results" not in r:
            raise SystemExit(f"{name}: the query failed: {json.dumps(r)[:600]}")
        out[name] = r["results"]["records"]
    return out


def _app_id():
    """AIO's own app for this dashboard, created once (never one of the Rev Intel apps)."""
    r = A.rest(f"/services/data/v62.0/wave/folders?q={APP_LABEL.replace(' ', '%20')}")
    for f in (r.get("folders", []) if isinstance(r, dict) else []):
        if f.get("label") == APP_LABEL:
            return f["id"]
    r = A.rest("/services/data/v62.0/wave/folders", "POST", {"label": APP_LABEL, "name": APP_LABEL.replace(" ", "_")})
    if not isinstance(r, dict) or not r.get("id"):
        raise SystemExit(f"Couldn't create the {APP_LABEL} app: {json.dumps(r)[:400]}")
    print(f"  created the {APP_LABEL} app ({r['id']})")
    return r["id"]


def _upsert(dash_id, app_id):
    """PATCH the recorded dashboard in place (PUT is 405; a re-POST would suffix the dev name); POST only the first time."""
    body = {"label": LABEL, "state": state(), "folder": {"id": app_id},
            "description": "Account 360 for the Account record page (AIO). Rebuilt by revintel account360."}
    if dash_id:
        r = A.rest(f"/services/data/v62.0/wave/dashboards/{dash_id}", "PATCH", body)
        if isinstance(r, dict) and r.get("id"):
            print(f"  updated in place: {dash_id}")
            return dash_id
        print(f"  update failed, details: {json.dumps(r)[:600]}")
        raise SystemExit("The dashboard wasn't updated.")
    r = A.rest("/services/data/v62.0/wave/dashboards", "POST", {**body, "name": "AIO_Account_360"})
    if not isinstance(r, dict) or not r.get("id"):
        raise SystemExit(f"The dashboard wasn't created: {json.dumps(r)[:800]}")
    print(f"  created: {r['id']}")
    return r["id"]


def run(plan=False, account=None):
    cfg = opt("ACCOUNT360", {})
    account = account or cfg.get("preview_account")
    if not account:
        rows = A.query("SELECT Name FROM Account WHERE Demo_External_ID__c != null ORDER BY Name LIMIT 1")
        account = rows[0]["Name"] if rows else None
    if not account:
        raise SystemExit("No account to check the queries with. Pass --account \"<name>\".")
    print(f"Checking every panel for {account}…", flush=True)
    for name, rows in check(account).items():
        print(f"  {name:20} {len(rows)} row(s)  {json.dumps(rows[:3])[:220]}", flush=True)
    if plan:
        print("\n--plan: nothing written.")
        return
    cp_path = os.path.join(OUT, "account360.json")
    cp = json.load(open(cp_path)) if os.path.exists(cp_path) else {}
    app_id = cp.get("app_id") or _app_id()
    dash_id = _upsert(cp.get("dashboard_id"), app_id)
    cp.update({"app_id": app_id, "dashboard_id": dash_id, "org": C.ORG_ALIAS})
    json.dump(cp, open(cp_path, "w"), indent=1)
    inst = A.sf("org", "display")["instanceUrl"]
    print(f"\nAccount 360 saved: {inst}/analytics/dashboard/{dash_id}")
