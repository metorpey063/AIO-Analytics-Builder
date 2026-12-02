"""Opportunity 360: a CRM Analytics dashboard for the Opportunity record page, on the org's real Rev Intel data.

    python3 -m revintel <demo> opty360 --plan     # run every query for one account and print it; writes nothing
    python3 -m revintel <demo> opty360            # create or update the dashboard (in the AIO Account Insights app)

A near-exact copy of the Sales 360 SDO "Opportunity Embedded" dashboard (assets/opty360_layout.json: one page of four
cards, their positions and styles). Like the SDO original it is about the opportunity's *account*: revenue and a
forecast, open pipeline and product whitespace, support cases and engagement. It shares its queries with Account 360
(revintel/account360.py) and adds the few that card layout needs. Every number reads datasets Revenue Insights and EAM
already sync (AD_Accounts, Opportunity2, OpptyProduct2, Activity2, Case1); no recipe, Data Sync or dataset change.

  - Revenue Trend & Forecast: Closed Won by quarter + a 4-quarter forecast band; Actual (last 12 months) vs the
    prior 12 months (there is no plan field in the synced data, so "planned" is the prior year)
  - Opportunity Pipeline: open amount, new pipeline this quarter vs last; created per month; Top Product Whitespace
  - Support Cases: total and open; open cases by status; the EAM engagement score and what it says about renewal
  - Engagement: win rate (closed deals, 24 months), open deals with activity in the last 10 days, activities in the
    last 30 days (+ per month) and days since the last touch

One account at a time through the same account selector as Account 360. On the Opportunity page the component's filter
narrows AD_Accounts to the opportunity's account ($AccountId), so every panel follows the record. Filtering Opportunity2
instead would hide the account's other deals, so the filter is on AD_Accounts. In Analytics Studio, pick an account on
the Instructions page (the "?" link). Updated in place on every run (PATCH).
"""

import copy
import json
import os
from datetime import date

from revintel.config import C, OUT, opt
from revintel import apply as A
from revintel import account360 as P
from revintel.account360 import _rich, _val, _bind, _stat, _saql_step, _money, _anchor, CLOSE_DAYS, INK, MUTED, RED

APP_LABEL = P.APP_LABEL
LABEL = "Opportunity 360"
LAYOUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "opty360_layout.json")
SEL, ACCT = P.SEL, P.ACCT
FILTER = '{"datasets":{"AD_Accounts":[{"fields":["Id"],"filter":{"operator":"matches","values":["$AccountId"]}}]}}'
SHARED = ("header_1", "revenue_forecast_1", "revenue_kpi_1", "pipeline_kpi_1", "peers_1", "propensity_1",
          "cases_status_1", "activity_trend_1")
MONTH = "CreatedDate_Year~~~CreatedDate_Month"
ACT_MONTH = "ActivityDate_Year~~~ActivityDate_Month"


def custom(acct=ACCT):
    """The queries this card layout adds to Account 360's. The argument is a binding in the dashboard, a literal for --plan."""
    a = acct.replace('"', '\\"') if acct != ACCT else acct
    opp = f'q = load "Opportunity2";\nq = filter q by \'Account.Name\' == "{a}";\n'
    acts = f'q = load "Activity2";\nq = filter q by \'Account.Name\' == "{a}" || \'Opp.Account.Name\' == "{a}";\n'
    cases = f'q = load "Case1";\nq = filter q by \'Account.Name\' == "{a}";\n'
    return {
        # Won in the last 12 months vs the 12 before: the prior year's total, and how much of it this year has reached (0-100)
        "plan_1": (_anchor(a) + opp + "q = filter q by 'IsWon' == \"true\";\n"
                   f"q = foreach q generate (case when {CLOSE_DAYS} <= 365 then 'Amount' else 0 end) as 'Cur', "
                   f"(case when {CLOSE_DAYS} > 365 && {CLOSE_DAYS} <= 730 then 'Amount' else 0 end) as 'Prev';\n"
                   "q = group q by all;\nq = foreach q generate sum('Cur') as 'Cur', sum('Prev') as 'Prev';\n"
                   "r = cogroup a by all left, q by all;\n"
                   "r = foreach r generate coalesce(sum(q.'Cur'), 0) as 'Cur', coalesce(sum(q.'Prev'), 0) as 'Prev';\n"
                   f"r = foreach r generate {_money(chr(39) + 'Prev' + chr(39))} as 'PrevValue', "
                   "(case when 'Prev' <= 0 then 100 when 'Cur' >= 'Prev' then 100 else 'Cur' / 'Prev' * 100 end) as 'Attain';"),
        # Pipeline created per month, last 12 months
        "pipeline_trend_1": (opp + "q = foreach q generate date_diff(\"day\", toDate('CreatedDate_sec_epoch'), now()) as 'Age', "
                             "toString(toDate('CreatedDate_sec_epoch'), \"yyyy~~~MM\") as '" + MONTH + "', 'Amount' as 'Amount';\n"
                             "q = filter q by 'Age' <= 365;\n"
                             f"q = group q by '{MONTH}';\nq = foreach q generate '{MONTH}', sum('Amount') as 'sum_Amount';\n"
                             f"q = order q by '{MONTH}' asc;"),
        "cases_total_1": (_anchor(a) + cases +
                          "q = foreach q generate (case when 'IsClosed' == \"false\" then 1 else 0 end) as 'Op';\n"
                          "q = group q by all;\nq = foreach q generate count() as 'T', sum('Op') as 'O';\n"
                          "r = cogroup a by all left, q by all;\n"
                          "r = foreach r generate number_to_string(coalesce(sum(q.'T'), 0), \"0\") as 'Total', "
                          "number_to_string(coalesce(sum(q.'O'), 0), \"0\") as 'Open';"),
        # Closed deals in the last 24 months that were won (0-100: a gauge's colour bands are 33 and 66 in its own units)
        "winrate_1": (_anchor(a) + opp + "q = filter q by 'IsClosed' == \"true\";\n"
                      f"q = foreach q generate {CLOSE_DAYS} as 'Age', (case when 'IsWon' == \"true\" then 1 else 0 end) as 'W';\n"
                      "q = filter q by 'Age' <= 730;\n"
                      "q = group q by all;\nq = foreach q generate sum('W') as 'W', count() as 'N';\n"
                      "r = cogroup a by all left, q by all;\n"
                      "r = foreach r generate coalesce(sum(q.'W'), 0) as 'W', coalesce(sum(q.'N'), 0) as 'N';\n"
                      "r = foreach r generate (case when 'N' == 0 then 0 else 'W' / 'N' * 100 end) as 'Rate';"),
        # Open deals with activity in the last NEGLECT_DAYS days (0-100): the other side of Account 360's Neglected tab
        "recent_1": (_anchor(a) + opp + "q = filter q by 'IsClosed' == \"false\";\n"
                     f"q = foreach q generate (case when 'DaysSinceLastActivity' < {P.NEGLECT_DAYS} then 1 else 0 end) as 'R';\n"
                     "q = group q by all;\nq = foreach q generate sum('R') as 'R', count() as 'N';\n"
                     "r = cogroup a by all left, q by all;\n"
                     "r = foreach r generate coalesce(sum(q.'R'), 0) as 'R', coalesce(sum(q.'N'), 0) as 'N';\n"
                     "r = foreach r generate (case when 'N' == 0 then 0 else 'R' / 'N' * 100 end) as 'Rate';"),
        "activity30_1": (_anchor(a) + acts +
                         f"q = foreach q generate {P.ACT_DAYS} as 'Days';\n"
                         "q = foreach q generate (case when 'Days' >= 0 && 'Days' < 30 then 1 else 0 end) as 'Cur', "
                         "(case when 'Days' >= 0 then 'Days' else null end) as 'Days';\n"
                         "q = group q by all;\nq = foreach q generate sum('Cur') as 'Cur', min('Days') as 'Since';\n"
                         "r = cogroup a by all left, q by all;\n"
                         "r = foreach r generate coalesce(sum(q.'Cur'), 0) as 'Cur', min(q.'Since') as 'Since';\n"
                         "r = foreach r generate number_to_string('Cur', \"0\") as 'Cur30', "
                         "(case when 'Since' is null then \"–\" else number_to_string('Since', \"0\") end) as 'DaysSince';"),
    }


def all_queries(acct=ACCT, industry=P.INDUSTRY, peers=P.PEERS):
    shared = P.queries(acct, industry, peers)
    return {**{k: shared[k] for k in SHARED}, **custom(acct)}


def _lines(*rows):
    """Left-aligned lines: (text, size, extra attrs); a row of runs is a list."""
    out = []
    for row in rows:
        row = row if isinstance(row, list) else [row]
        out.append(("left", [(t, dict({"size": s}, **x)) for t, s, x in row]))
    return out


def _gauge(widgets, name, step, field):
    p = widgets[name]["parameters"]
    p.update({"step": step, "max": 100, "referenceLines": [], "columnMap": {"trellis": [], "plots": [field]}})


def state():
    ref = json.load(open(LAYOUT))
    widgets = copy.deepcopy(ref["widgets"])
    layout = copy.deepcopy(ref["gridLayouts"][0])

    steps = {SEL: {"type": "aggregateflex", "label": "Account", "datasets": [{"name": "AD_Accounts"}],
                   "query": {"query": json.dumps({"measures": [["count", "*"]], "groups": ["Name"],
                                                  "order": [["Name", {"ascending": True}]]}), "version": -1.0},
                   "selectMode": "singlerequired", "useGlobal": True, "broadcastFacet": False,
                   "receiveFacetSource": {"mode": "none", "steps": []}, "isGlobal": False,
                   "visualizationParameters": {"options": {}}}}
    for name, saql in all_queries().items():
        steps[name] = _saql_step(saql, name.rsplit("_", 1)[0].replace("_", " ").title())

    colored = lambda step: _bind(step, "PillColor")   # noqa: E731

    # Revenue Trend & Forecast / Actual vs Prior Year
    P._chart(widgets, "chart_2", "revenue_forecast_1")
    lg = widgets["chart_2"]["parameters"]["tooltip"]["content"]["legend"]
    lg["dimensions"], lg["measures"] = ["CloseDate_Year~~~CloseDate_Quarter"], ["A"]
    widgets["chart_2"]["parameters"]["timeAxis"]["referenceLines"] = []
    # the SDO copy dates its TODAY line 2020/01/01, which draws every point as forecast (dotted): put it at this quarter
    today = date.today()
    widgets["chart_2"]["parameters"]["timeAxis"]["predictiveLine"]["time"] = f"{today.year}/{3 * ((today.month - 1) // 3) + 1:02d}/01"
    widgets["text_6"] = _rich([("left", [(" Actual vs Prior Year", {"size": "14px", "color": INK, "bold": True})])])
    widgets["text_5"] = _rich(_lines(("Last 12 months", "13px", {}), ("[Value]", "24px", {"bold": True}),
                                     ("[Pill]", "13px", {"bold": True, "color": colored("revenue_kpi_1")})),
                              {"Value": _val("revenue_kpi_1", "Value"), "Pill": _val("revenue_kpi_1", "Pill")})
    widgets["text_12"] = _rich(_lines(("Prior 12 months", "13px", {"color": "#7d98b3"}),
                                      ("[PrevValue]", "24px", {"color": "#7d98b3"})),
                               {"PrevValue": _val("plan_1", "PrevValue")})
    _gauge(widgets, "chart_5", "plan_1", "Attain")

    # Opportunity Pipeline / Top Product Whitespace
    widgets["text_20"] = _rich(_lines(("[Value]", "24px", {"bold": True}),
                                      ("[Pill]", "13px", {"bold": True, "color": colored("pipeline_kpi_1")})),
                               {"Value": _val("pipeline_kpi_1", "Value"), "Pill": _val("pipeline_kpi_1", "Pill")})
    P._chart(widgets, "chart_1", "pipeline_trend_1",
             {"split": [], "trellis": [], "plots": ["sum_Amount"], "dimensionAxis": [MONTH]})
    widgets["chart_1"]["parameters"]["tooltip"]["content"]["legend"].update(
        {"dimensions": [MONTH], "measures": ["sum_Amount"], "customizeLegend": True, "showDimensions": False})
    P._chart(widgets, "chart_7", "propensity_1", {"trellis": [], "dimensionAxis": ["Product_Name"], "plots": ["sum_Propensity_to_Buy"]})
    widgets["chart_7"]["parameters"]["valueType"] = "none"

    # Support Cases / Account Health Score
    widgets["text_23"] = _rich(_lines(("Total", "13px", {}), ("[Total]", "24px", {"bold": True})),
                               {"Total": _val("cases_total_1", "Total")})
    widgets["text_24"] = _rich(_lines(("Open", "13px", {}), ("[Open]", "24px", {"bold": True})),
                               {"Open": _val("cases_total_1", "Open")})
    P._chart(widgets, "chart_4", "cases_status_1",
             {"split": ["Status"], "trellis": [], "dimensionAxis": [], "plots": ["count"]})
    widgets["chart_4"]["parameters"]["legend"].update({"show": True, "showHeader": False, "position": "bottom-center"})
    widgets["text_15"] = _rich(_lines(("[Score]", "24px", {"bold": True}),
                                      ("[Health] engagement", "13px", {"bold": True, "color": _bind("header_1", "HealthColor")})),
                               {"Score": _val("header_1", "Score"), "Health": _val("header_1", "Health")})
    widgets["text_4"] = _rich(_lines([("Accounts with this engagement score are ", "12px", {}),
                                      ("[Outlook]", "12px", {"bold": True, "color": _bind("header_1", "HealthColor")}),
                                      (" to renew in the next 12 months.", "12px", {})]),
                              {"Outlook": _val("header_1", "Outlook")})

    # Engagement
    widgets["text_3"] = _rich(_lines(("Win Rate %", "16px", {"bold": True})))
    _gauge(widgets, "chart_3", "winrate_1", "Rate")
    widgets["text_14"] = _rich(_lines(("Recent", "16px", {"bold": True}), ("Activity %", "16px", {"bold": True})))
    _gauge(widgets, "chart_6", "recent_1", "Rate")
    widgets["text_25"] = _rich(_lines(("[Cur30]", "24px", {"bold": True})),
                               {"Cur30": _val("activity30_1", "Cur30")})
    P._chart(widgets, "chart_8", "activity_trend_1", {"split": [], "trellis": [], "plots": ["count"], "dimensionAxis": [ACT_MONTH]})
    widgets["chart_8"]["parameters"]["tooltip"]["content"]["legend"].update({"dimensions": [ACT_MONTH], "measures": ["count"]})
    widgets["text_19"] = _rich([("left", [(" Activities, last 30 days", {"size": "14px", "color": INK, "bold": True})])])
    widgets["text_2"] = _rich(_lines(("Days Since Last Touch", "13px", {}),
                                     ("[DaysSince]", "24px", {"bold": True, "color": RED})),
                              {"DaysSince": _val("activity30_1", "DaysSince")})

    # Instructions page: notes, and the account selector for previewing in Analytics Studio
    t = {"color": "#091a3e", "size": "12px"}
    b = dict(t, bold=True)
    widgets["ins_title"] = _rich([("left", [("About this dashboard | ", {"color": INK, "size": "14px", "bold": True}),
                                            (LABEL, {"color": "#54698d", "size": "14px", "bold": True})])])
    widgets["ins_body"] = _rich([
        ("left", [("A 360 view of an opportunity's account, built for the Opportunity record page. Every number reads this "
                   "org's real Revenue Insights and Einstein Account Management data.", t)]),
        ("left", [("", t)]),
        ("left", [("Win Rate", b), (": closed opportunities won in the last 24 months. ", t),
                  ("Recent Activity", b), (f": open opportunities with activity in the last {P.NEGLECT_DAYS} days. ", t),
                  ("Prior 12 months", b), (": there is no plan field in the synced data, so the prior year is the benchmark.", t)]),
        ("left", [("", t)]),
        ("left", [("On the Opportunity page the component filters AD_Accounts to the opportunity's account ($AccountId), so the "
                   "selector holds just that account. To rebuild: ", t), ("python3 -m revintel <demo> opty360", b), (".", t)]),
        ("left", [("", t)]),
        ("left", [("Preview another account:", b)])])
    widgets["ins_select"] = {"type": "listselector", "parameters": {
        "step": SEL, "title": "Account", "displayMode": "filter", "instant": True, "compact": False,
        "exploreLink": False, "showActionMenu": False, "filterStyle": {"titleColor": "#54698d", "valueColor": INK}}}

    # Layout: the sparkline under Account Health and the bars under Days Since Last Touch have no data here; their text widens
    removed = {"chart_10", "chart_9", "text_22"}
    for page in layout["pages"]:
        page["widgets"] = [w for w in page["widgets"] if w["name"] not in removed]
        for w in page["widgets"]:
            if w["name"] in ("text_15", "text_2"):
                w["colspan"] = 12
            if w["name"] == "chart_4":   # the status legend sits under the bar, where the SDO's hand-made legend text was
                w["rowspan"] = 6
    used = {w["name"] for p in layout["pages"] for w in p["widgets"]}
    missing = used - set(widgets)
    if missing:
        raise SystemExit(f"layout widgets with no definition: {sorted(missing)}")
    widgets = {k: v for k, v in widgets.items() if k in used}
    return {"steps": steps, "widgets": widgets, "filters": [], "parameters": [], "layouts": [],
            "dataSourceLinksInfo": {"enableAutomaticLinking": False, "excludeRelationships": [], "links": []},
            "widgetStyle": ref["widgetStyle"], "gridLayouts": [layout]}


def check(account):
    """Run every panel query for one account, resolving the bindings the way the dashboard does."""
    head = P._run(all_queries(account)["header_1"])
    industry = head[0]["Industry"] if head else ""
    peers = P._run(all_queries(account, industry)["peers_1"])
    n = (peers[0]["N"] if peers else 0) or 1
    return {name: P._run(saql) for name, saql in all_queries(account, industry, str(n)).items()}


def _upsert(dash_id, app_id):
    body = {"label": LABEL, "state": state(), "folder": {"id": app_id},
            "description": "Opportunity 360 for the Opportunity record page (AIO). Rebuilt by revintel opty360."}
    if dash_id:
        r = A.rest(f"/services/data/v66.0/wave/dashboards/{dash_id}", "PATCH", body)
        if isinstance(r, dict) and r.get("id"):
            print(f"  updated in place: {dash_id}")
            return dash_id
        print(f"  update failed, details: {json.dumps(r)[:600]}")
        raise SystemExit("The dashboard wasn't updated.")
    r = A.rest("/services/data/v66.0/wave/dashboards", "POST", {**body, "name": "AIO_Opportunity_360"})
    if not isinstance(r, dict) or not r.get("id"):
        raise SystemExit(f"The dashboard wasn't created: {json.dumps(r)[:800]}")
    print(f"  created: {r['id']}")
    return r["id"]


def run(plan=False, account=None):
    cfg = opt("ACCOUNT360", {})
    account = account or cfg.get("preview_account") or P._featured_account()
    if not account:
        rows = A.query("SELECT Name FROM Account WHERE Demo_External_ID__c != null ORDER BY Name LIMIT 1")
        account = rows[0]["Name"] if rows else None
    if not account:
        raise SystemExit("No account to check the queries with. Pass --account \"<name>\".")
    print(f"Checking every panel for {account}…", flush=True)
    for name, rows in check(account).items():
        print(f"  {name:20} {len(rows)} row(s)  {json.dumps(rows[:3], ensure_ascii=False)[:240]}", flush=True)
    if plan:
        state()
        print("\n--plan: nothing written.")
        return
    cp_path = os.path.join(OUT, "opty360.json")
    cp = json.load(open(cp_path)) if os.path.exists(cp_path) else {}
    a360 = os.path.join(OUT, "account360.json")
    app_id = cp.get("app_id") or (json.load(open(a360)).get("app_id") if os.path.exists(a360) else None) or P._app_id()
    dash_id = _upsert(cp.get("dashboard_id"), app_id)
    cp.update({"app_id": app_id, "dashboard_id": dash_id, "org": C.ORG_ALIAS})
    json.dump(cp, open(cp_path, "w"), indent=1)
    inst = A.sf("org", "display")["instanceUrl"]
    print(f"\nOpportunity 360 saved: {inst}/analytics/dashboard/{dash_id}")
    print("To put it on the Opportunity page: Lightning App Builder → CRM Analytics Dashboard component → dashboard "
          f"\"{LABEL}\" ({APP_LABEL} app), height about 360 px, title off, filter:\n  {FILTER}")
