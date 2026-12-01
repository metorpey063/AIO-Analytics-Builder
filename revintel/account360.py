"""Account 360: a CRM Analytics dashboard for the Account record page, on the org's real Rev Intel data.

    python3 -m revintel <demo> account360 --plan     # run every query for one account and print it; writes nothing
    python3 -m revintel <demo> account360            # create or update the dashboard (its own app; datasets untouched)

A near-exact copy of the Sales 360 SDO "Account Embedded" dashboard (assets/account360_layout.json: its pages,
containers, positions, styles and tab links), with every number, sentence and chart read from datasets Revenue
Insights and EAM already sync: AD_Accounts, Opportunity2, OpptyProduct2, Activity2 and Case1. No recipe, Data Sync
or dataset change. Three cards, each with two tabs (the links); every combination of tabs is its own page (Home1-8):
  - Revenue: Closed Won, last 12 months vs the 12 before. Tabs: Revenue Forecast (won by quarter + a 4-quarter
    forecast band), Products (won by product, a tooltip with won vs open)
  - Open Pipeline: open amount; new pipeline this quarter vs last. Tabs: Propensity to Buy (products the account
    doesn't own, ranked by the share of same-industry accounts that bought them), Neglected Opportunities (open, no
    activity in 30+ days)
  - Engagement Score: EAM's score and band; activity in the last 30 days vs the 30 before. Tabs: Support Cases (open,
    sentiment, escalated, by status), Account Activities (days since activity, overdue, by month)
One account at a time: an account selector step (AD_Accounts, single required) drives every query through bindings.
On the Account page, the component's filter narrows AD_Accounts to the record, so the selector holds just that
account. In Analytics Studio, pick one on the Instructions page (the "?" link). Updated in place on every run (PATCH).
"""

import copy
import json
import os

from revintel.config import C, OUT, opt
from revintel import apply as A

APP_LABEL = "AIO Account Insights"
LABEL = "Account 360"
LAYOUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "account360_layout.json")
SEL = "account_1"                                                   # the selector step
ACCT = '{{cell(%s.selection, 0, "Name").asString()}}' % SEL         # the selected account's name
INDUSTRY = '{{cell(header_1.result, 0, "Industry").asString()}}'
PEERS = '{{cell(peers_1.result, 0, "N").asString()}}'
DATASETS = ("AD_Accounts", "Opportunity2", "OpptyProduct2", "Activity2", "Case1")
NEGLECT_DAYS = 10
# The record page component's filter: narrows AD_Accounts (the account selector) to the record
FILTER = '{"datasets":{"AD_Accounts":[{"fields":["Id"],"filter":{"operator":"matches","values":["$Id"]}}]}}'
INK, RED, GREEN, MUTED = "#020821", "#b50e03", "#006714", "#16325c"
BIG = "32px"                                                        # the example's 42px clips in the record page's column
DOWN_BG, UP_BG = "rgb(254, 240, 243)", "rgb(205, 239, 196)"

# Money as "$4.7M" / "$483K" (text widgets can't format numbers, so the queries do)
MONEY = ('(case when {x} >= 1000000 then "$" + number_to_string({x} / 1000000, "#,##0.0") + "M" '
         'when {x} >= 1000 then "$" + number_to_string({x} / 1000, "#,##0") + "K" '
         'else "$" + number_to_string({x}, "#,##0") end)')
CLOSE_DAYS = "date_diff(\"day\", toDate('CloseDate_sec_epoch'), now())"
ACT_DAYS = "date_diff(\"day\", toDate(coalesce('ActivityDate_sec_epoch', 'CreatedDate_sec_epoch')), now())"


def _money(x):
    return MONEY.format(x=x)


def _pct(x):
    return f'number_to_string(abs({x}), "0") + "%"'


def _arrow(x):
    return f'(case when {x} < 0 then "⬇ " else "⬆ " end)'


def _color(x):
    """The pill's text colour and background: red when it fell, green when it rose."""
    return (f'(case when {x} < 0 then "{RED}" else "{GREEN}" end) as \'PillColor\', '
            f'(case when {x} < 0 then "{DOWN_BG}" else "{UP_BG}" end)')


def _anchor(a):
    """One row for the account, so a KPI reads 0 (not blank) when the account has no matching records."""
    return f'a = load "AD_Accounts";\na = filter a by \'Name\' == "{a}";\na = group a by all;\na = foreach a generate count() as \'One\';\n'


def queries(acct=ACCT, industry=INDUSTRY, peers=PEERS):
    """Step name -> SAQL. The arguments are bindings in the dashboard, literals for --plan."""
    a = acct.replace('"', '\\"') if acct != ACCT else acct
    ind = industry.replace('"', '\\"') if industry != INDUSTRY else industry
    opp = f'q = load "Opportunity2";\nq = filter q by \'Account.Name\' == "{a}";\n'
    lines = f'q = load "OpptyProduct2";\nq = filter q by \'Opportunity.Account.Name\' == "{a}";\n'
    acts = (f'q = load "Activity2";\nq = filter q by \'Account.Name\' == "{a}" || \'Opp.Account.Name\' == "{a}";\n')  # the roll logs on the opportunity
    cases = f'q = load "Case1";\nq = filter q by \'Account.Name\' == "{a}";\n'
    return {
        "header_1": (f'q = load "AD_Accounts";\nq = filter q by \'Name\' == "{a}";\n'
                     "q = foreach q generate 'Name' as 'Name', 'Industry' as 'Industry', 'Engagement.Score' as 'Score', "
                     "'Engagement.Health' as 'Health', 'Engagement.Color' as 'HealthColor', 'DaysSinceLastActivity' as 'DaysSince', "
                     "(case when 'Engagement.Health' == \"High\" then \"very likely\" when 'Engagement.Health' == \"Medium\" "
                     "then \"likely\" else \"unlikely\" end) as 'Outlook';\nq = limit q 1;"),
        # Revenue: Closed Won in the last 12 months vs the 12 before
        "revenue_kpi_1": (_anchor(a) + opp + "q = filter q by 'IsWon' == \"true\";\n"
                          f"q = foreach q generate (case when {CLOSE_DAYS} <= 365 then 'Amount' else 0 end) as 'Cur', "
                          f"(case when {CLOSE_DAYS} > 365 && {CLOSE_DAYS} <= 730 then 'Amount' else 0 end) as 'Prev';\n"
                          "q = group q by all;\nq = foreach q generate sum('Cur') as 'Cur', sum('Prev') as 'Prev';\n"
                          "r = cogroup a by all left, q by all;\n"
                          "r = foreach r generate coalesce(sum(q.'Cur'), 0) as 'Cur', coalesce(sum(q.'Prev'), 0) as 'Prev';\n"
                          "r = foreach r generate 'Cur', 'Prev', 'Cur' - 'Prev' as 'Delta', "
                          "(case when 'Prev' > 0 then ('Cur' - 'Prev') / 'Prev' * 100 else 0 end) as 'Pct';\n"
                          f"r = foreach r generate {_money(chr(39) + 'Cur' + chr(39))} as 'Value', "
                          f"(case when 'Prev' == 0 then \"New this year\" else {_arrow(chr(39) + 'Pct' + chr(39))} + {_pct(chr(39) + 'Pct' + chr(39))} + \" vs Prior Year\" end) as 'Pill', "
                          f"{_color(chr(39) + 'Delta' + chr(39))} as 'PillBg', "
                          "(case when 'Prev' == 0 then \"No Closed Won revenue in the 12 months before this year.\" "
                          "else \"In the last 12 months, Revenue is \" + (case when 'Delta' < 0 then \"down \" else \"up \" end) + "
                          f"{_pct(chr(39) + 'Pct' + chr(39))} + \" (\" + {_money('abs(' + chr(39) + 'Delta' + chr(39) + ')')} + \") compared to \" + "
                          f"{_money(chr(39) + 'Prev' + chr(39))} + \" the year before.\" end) as 'Desc';"),
        # Won by quarter for two years, and a 4-quarter forecast band (the example's timeseries pattern)
        "revenue_forecast_1": (opp + "q = filter q by 'IsWon' == \"true\";\n"
                               "q = filter q by date('CloseDate_Year', 'CloseDate_Month', 'CloseDate_Day') in [\"24 months ago\"..\"current day\"];\n"
                               "q = group q by ('CloseDate_Year', 'CloseDate_Quarter');\n"
                               "q = foreach q generate 'CloseDate_Year' as 'CloseDate_Year', 'CloseDate_Quarter' as 'CloseDate_Quarter', sum('Amount') as 'A';\n"
                               "q = fill q by (dateCols=('CloseDate_Year', 'CloseDate_Quarter', \"Y-Q\"));\n"
                               "q = timeseries q generate 'A' as 'fRevenue' with (dateCols=('CloseDate_Year', 'CloseDate_Quarter', \"Y-Q\"), length=4, predictionInterval=80);\n"
                               "q = foreach q generate 'CloseDate_Year' + \"~~~\" + 'CloseDate_Quarter' as 'CloseDate_Year~~~CloseDate_Quarter', "
                               "(case when 'fRevenue_high_80' is null then coalesce('A', 0) else 'fRevenue' end) as 'A', "
                               "'fRevenue_high_80' as 'fRevenue_high_95', (case when 'fRevenue_low_80' < 0 then 0 else 'fRevenue_low_80' end) as 'fRevenue_low_95';\n"
                               "q = order q by 'CloseDate_Year~~~CloseDate_Quarter' asc;"),
        "products_won_1": (lines + "q = filter q by 'Opportunity.IsWon' == \"true\" && 'TotalPrice' > 0;\n"
                           "q = group q by 'Product.Name';\nq = foreach q generate 'Product.Name' as 'Product_Name', sum('TotalPrice') as 'sum_Product_Owned';\n"
                           "q = order q by 'sum_Product_Owned' desc;"),
        # Tooltip on the treemap: won vs open per product
        "products_detail_1": (lines + "q = filter q by 'TotalPrice' > 0;\n"
                              "q = foreach q generate 'Product.Name' as 'Product_Name', "
                              "(case when 'Opportunity.IsWon' == \"true\" then 'TotalPrice' else 0 end) as 'Won', "
                              "(case when 'Opportunity.IsClosed' == \"false\" then 'TotalPrice' else 0 end) as 'Open';\n"
                              "q = group q by 'Product_Name';\n"
                              "q = foreach q generate 'Product_Name', count() as 'sum_Product_Owned', sum('Won') as 'sum_Amount', sum('Open') as 'sum_Propensity_to_Buy';\n"
                              "q = order q by 'sum_Amount' desc;"),
        # Open pipeline, and new pipeline (created) this quarter vs last
        "pipeline_kpi_1": (_anchor(a) + opp +
                           "c = filter q by date('CreatedDate_Year', 'CreatedDate_Month', 'CreatedDate_Day') in [\"current quarter\"..\"current quarter\"];\n"
                           "c = group c by all;\nc = foreach c generate sum('Amount') as 'New';\n"
                           "p = filter q by date('CreatedDate_Year', 'CreatedDate_Month', 'CreatedDate_Day') in [\"1 quarter ago\"..\"1 quarter ago\"];\n"
                           "p = group p by all;\np = foreach p generate sum('Amount') as 'Last';\n"
                           "q = foreach q generate (case when 'IsClosed' == \"false\" then 'Amount' else 0 end) as 'Open';\n"
                           "q = group q by all;\nq = foreach q generate sum('Open') as 'Open';\n"
                           "r = cogroup a by all left, q by all;\nr = foreach r generate coalesce(sum(q.'Open'), 0) as 'Open';\n"
                           "r = cogroup r by all left, c by all;\nr = foreach r generate sum(r.'Open') as 'Open', coalesce(sum(c.'New'), 0) as 'New';\n"
                           "r = cogroup r by all left, p by all;\n"
                           "r = foreach r generate sum(r.'Open') as 'Open', sum(r.'New') as 'New', coalesce(sum(p.'Last'), 0) as 'Last';\n"
                           "r = foreach r generate 'Open', 'New', 'Last', 'New' - 'Last' as 'Delta', "
                           "(case when 'Last' > 0 then ('New' - 'Last') / 'Last' * 100 else 0 end) as 'Pct';\n"
                           f"r = foreach r generate {_money(chr(39) + 'Open' + chr(39))} as 'Value', "
                           f"(case when 'Last' == 0 then \"No new last quarter\" else {_arrow(chr(39) + 'Pct' + chr(39))} + {_pct(chr(39) + 'Pct' + chr(39))} + \" Quarterly\" end) as 'Pill', "
                           f"{_color(chr(39) + 'Delta' + chr(39))} as 'PillBg', "
                           "(case when 'Last' == 0 then \"This quarter, New Pipeline is \" + " + _money("'New'") + " + \" (none was created last quarter).\" "
                           "else \"This quarter, New Pipeline is \" + (case when 'Delta' < 0 then \"down \" else \"up \" end) + "
                           f"{_pct(chr(39) + 'Pct' + chr(39))} + \" (\" + {_money('abs(' + chr(39) + 'Delta' + chr(39) + ')')} + \") relative to last quarter.\" end) as 'Desc';"),
        # Same-industry accounts (the denominator for propensity). From Opportunity2, not AD_Accounts: on the record
        # page the component filter narrows every AD_Accounts step to the one account, which would leave no peers
        "peers_1": (f'q = load "Opportunity2";\nq = filter q by \'Account.Industry\' == "{ind}" && \'Account.Name\' != "{a}";\n'
                    "q = group q by all;\nq = foreach q generate unique('AccountId') as 'N';"),
        # Products this account has never bought, ranked by the share of same-industry accounts that bought them
        "propensity_1": ('b = load "OpptyProduct2";\n'
                         f'b = filter b by \'Opportunity.Account.Industry\' == "{ind}" && \'Opportunity.Account.Name\' != "{a}" && \'Opportunity.IsWon\' == "true";\n'
                         "b = group b by 'Product.Name';\nb = foreach b generate 'Product.Name' as 'Product_Name', unique('Opportunity.AccountId') as 'Buyers';\n"
                         + lines.replace("q = ", "o = ").replace("q by", "o by") +
                         "o = filter o by 'Opportunity.IsWon' == \"true\";\n"
                         "o = group o by 'Product.Name';\no = foreach o generate 'Product.Name' as 'Product_Name', count() as 'Owned';\n"
                         "r = cogroup b by 'Product_Name' left, o by 'Product_Name';\n"
                         "r = foreach r generate b.'Product_Name' as 'Product_Name', sum(b.'Buyers') as 'Buyers', coalesce(sum(o.'Owned'), 0) as 'Owned';\n"
                         "r = filter r by 'Owned' == 0;\n"
                         f"r = foreach r generate 'Product_Name', round('Buyers' / {peers} * 100, 0) as 'sum_Propensity_to_Buy';\n"
                         "r = order r by 'sum_Propensity_to_Buy' desc;\nr = limit r 6;"),
        # Neglected: open, no activity in NEGLECT_DAYS+ days (pyramid: amount vs win probability, and its tooltip table)
        "neglected_1": (opp + f"q = filter q by 'IsClosed' == \"false\" && 'DaysSinceLastActivity' >= {NEGLECT_DAYS};\n"
                        "q = group q by 'Name';\n"
                        "q = foreach q generate 'Name' as 'Name', count() as 'count', sum('Amount') as 'sum_Amount', sum('Probability') as 'sum_Probability';\n"
                        "q = order q by 'sum_Amount' desc;\nq = limit q 8;"),
        "neglected_detail_1": (opp + f"q = filter q by 'IsClosed' == \"false\" && 'DaysSinceLastActivity' >= {NEGLECT_DAYS};\n"
                               "q = foreach q generate 'Name' as 'Name', 'Amount' as 'Amount', 'StageName' as 'Stage', 'DaysSinceLastActivity' as 'Days Idle';\n"
                               "q = order q by 'Amount' desc;\nq = limit q 8;"),
        # Engagement: activities in the last 30 days vs the 30 before; overdue. An activity's date is its due date, or
        # when it was logged if it has none (the roll's logged calls), the way the record page's Activity timeline dates it
        "activity_kpi_1": (_anchor(a) + acts +
                           f"q = foreach q generate {ACT_DAYS} as 'Days', (case when 'IsOverdue' == \"true\" then 1 else 0 end) as 'Ov';\n"
                           "q = foreach q generate (case when 'Days' >= 0 && 'Days' < 30 then 1 else 0 end) as 'Cur', "
                           "(case when 'Days' >= 30 && 'Days' < 60 then 1 else 0 end) as 'Prev', 'Ov', (case when 'Days' >= 0 then 'Days' else null end) as 'Days';\n"
                           "q = group q by all;\nq = foreach q generate sum('Ov') as 'Overdue', sum('Cur') as 'Cur', sum('Prev') as 'Prev', min('Days') as 'Since';\n"
                           "r = cogroup a by all left, q by all;\n"
                           "r = foreach r generate coalesce(sum(q.'Overdue'), 0) as 'Overdue', coalesce(sum(q.'Cur'), 0) as 'Cur', coalesce(sum(q.'Prev'), 0) as 'Prev', min(q.'Since') as 'Since';\n"
                           "r = foreach r generate number_to_string('Overdue', \"0\") as 'Overdue', 'Cur', 'Prev', "
                           "(case when 'Since' is null then \"–\" else number_to_string('Since', \"0\") end) as 'DaysSince', "
                           "(case when 'Cur' == 0 then -1 else 'Cur' - 'Prev' end) as 'Delta', "
                           "(case when 'Prev' > 0 then ('Cur' - 'Prev') / 'Prev' * 100 else 0 end) as 'Pct';\n"
                           f"r = foreach r generate 'Overdue', 'DaysSince', (case when 'Cur' == 0 then \"No Recent Activity\" "
                           f"when 'Prev' == 0 then \"⬆ New Activity\" else {_arrow(chr(39) + 'Pct' + chr(39))} + {_pct(chr(39) + 'Pct' + chr(39))} + \" Monthly\" end) as 'Pill', "
                           f"{_color(chr(39) + 'Delta' + chr(39))} as 'PillBg';"),
        "activity_trend_1": (acts + "q = foreach q generate coalesce('ActivityDate_sec_epoch', 'CreatedDate_sec_epoch') as 'T';\n"
                             f"q = filter q by date_diff(\"day\", toDate('T'), now()) <= 365;\n"
                             "q = foreach q generate toString(toDate('T'), \"yyyy~~~MM\") as 'ActivityDate_Year~~~ActivityDate_Month';\n"
                             "q = group q by 'ActivityDate_Year~~~ActivityDate_Month';\n"
                             "q = foreach q generate 'ActivityDate_Year~~~ActivityDate_Month', count() as 'count';\n"
                             "q = order q by 'ActivityDate_Year~~~ActivityDate_Month' asc;"),
        # Support cases: open, sentiment (case description sentiment: 🟢 9, 🟡 6, 🔴 3, as 1-10), escalated
        "cases_kpi_1": (_anchor(a) + cases + "q = filter q by 'IsClosed' == \"false\";\n"
                        "q = foreach q generate (case when 'DescriptionSentimentRating' == \"🟢\" then 9 "
                        "when 'DescriptionSentimentRating' == \"🟡\" then 6 when 'DescriptionSentimentRating' == \"🔴\" then 3 else 6 end) as 'Sent', "
                        "(case when 'Status' == \"Escalated\" || 'IsEscalated' == \"true\" then 1 else 0 end) as 'Esc';\n"
                        "q = group q by all;\nq = foreach q generate count() as 'Total', avg('Sent') as 'Sent', sum('Esc') as 'Esc';\n"
                        "r = cogroup a by all left, q by all;\n"
                        "r = foreach r generate coalesce(sum(q.'Total'), 0) as 'Total', sum(q.'Sent') as 'Sent', coalesce(sum(q.'Esc'), 0) as 'Esc';\n"
                        "r = foreach r generate number_to_string('Total', \"0\") as 'Total', "
                        "(case when 'Sent' is null then \"–\" else number_to_string('Sent', \"0\") end) as 'Sentiment', "
                        "number_to_string('Esc', \"0\") as 'Escalated', (case when 'Esc' > 0 then \" ⚠\" else \"\" end) as 'Warn';"),
        "cases_status_1": (cases + "q = filter q by 'IsClosed' == \"false\";\n"
                           "q = group q by 'Status';\nq = foreach q generate 'Status' as 'Status', count() as 'count';\n"
                           "q = order q by 'count' desc;"),
    }


# ---- widgets ------------------------------------------------------------------------------------------------

def _rich(lines, values=None, menu=False):
    """A text widget from lines of runs: lines = [(align, [(text, attrs), ...]), ...]; [Field] tokens bind to values."""
    rich = []
    for align, runs in lines:
        rich += [{"attributes": dict(attrs), "insert": t} for t, attrs in runs]
        rich.append({"attributes": {"align": align}, "insert": "\n"})
    content = {"richTextContent": rich}
    if values:
        content["values"] = values
    return {"type": "text", "parameters": {"content": content, "interactions": [], "showActionMenu": menu}}


def _val(step, field):
    return {"field": field, "sourceType": "result", "step": step}


def _bind(step, field):
    return '{{cell(%s.result, 0, "%s").asString()}}' % (step, field)


def _big(step, field="Value"):
    return _rich([("right", [(f"[{field}]", {"size": BIG, "bold": True})])], {field: _val(step, field)}, menu=True)


def _pill(step):
    color = _bind(step, "PillColor")
    return _rich([("center", [(" ", {"color": color, "size": "14px", "bold": True}),
                              ("[Pill]", {"color": color, "size": "14px", "bold": True})])], {"Pill": _val(step, "Pill")})


def _desc(step, field="Desc"):
    return _rich([("left", [(f"[{field}]", {"size": "12px"})])], {field: _val(step, field)})


def _stat(label, step, field, warn=None):
    runs = [("center", [(label, {"size": "12px"})]), ("center", [(f"[{field}]", {"size": "24px", "bold": True})])]
    vals = {field: _val(step, field)}
    if warn:
        runs[1][1].append((f"[{warn}]", {"color": RED, "size": "24px"}))
        vals[warn] = _val(step, warn)
    return _rich(runs, vals, menu=True)


def _instructions():
    t = {"color": "#091a3e", "size": "12px"}
    b = dict(t, bold=True)
    return {
        "text_1": _rich([("left", [("About this dashboard | ", {"color": INK, "size": "14px", "bold": True}),
                                   (LABEL, {"color": "#54698d", "size": "14px", "bold": True})])]),
        "text_9": _rich([
            ("left", [("A 360 view of one account, built for the Account record page. Every number, sentence and chart "
                       "reads this org's real Revenue Insights and Einstein Account Management data: opportunities, "
                       "products, activities, cases and the EAM engagement score.", t)]),
            ("left", [("", t)]),
            ("left", [("Revenue", b), (" compares Closed Won in the last 12 months with the 12 before. ", t),
                      ("Open Pipeline", b), (" compares pipeline created this quarter with last quarter. ", t),
                      ("Engagement Score", b), (" compares activity in the last 30 days with the 30 before.", t)]),
            ("left", [("", t)]),
            ("left", [("Preview another account:", b)]),
        ]),
        "text_11": _rich([
            ("left", [("FAQ", {"size": "14px", "bold": True})]),
            ("left", [("- ", t), ("How does it follow the record?", dict(t, underline=True)),
                      (" On the Account page, the component filters AD_Accounts to the record, so the account selector holds just that account and every panel follows it.", t)]),
            ("left", [("- ", t), ("Propensity to Buy", dict(t, underline=True)),
                      (": products the account has never bought, ranked by the share of other accounts in its industry that bought them.", t)]),
            ("left", [("- ", t), ("Neglected Opportunities", dict(t, underline=True)),
                      (f": open opportunities with no activity in {NEGLECT_DAYS} or more days.", t)]),
            ("left", [("- ", t), ("Sentiment (1-10)", dict(t, underline=True)),
                      (": the case description sentiment on open cases (green 9, yellow 6, red 3), averaged.", t)]),
            ("left", [("- ", t), ("How do I update it", dict(t, underline=True)),
                      ("? Change the CRM records, then refresh CRM Analytics. AIO rebuilds the dashboard with ", t),
                      ("python3 -m revintel <demo> account360", b), (".", t)]),
        ]),
    }


def _chart(widgets, name, step, column_map=None, **extra):
    p = widgets[name]["parameters"]
    p["step"] = step
    if column_map is not None:
        p["columnMap"] = column_map
    p.update(extra)


def _check_links(layout, widgets):
    """Each page is one tab per card; check every page link lands on the page with that one tab switched."""
    tabs = {}
    for p in layout["pages"]:
        if not p["label"].startswith("Home"):
            continue
        sel = frozenset(widgets[w["name"]]["parameters"]["text"] for w in p["widgets"]
                        if w["name"].startswith("link_") and widgets[w["name"]]["parameters"].get("destinationType") == "lens")
        tabs[sel] = p["name"]
    groups = [{"Revenue Forecast", "Products"}, {"Propensity to Buy", "Neglected Opportunities"},
              {"Support Cases", "Account Activities"}]
    for p in layout["pages"]:
        if not p["label"].startswith("Home"):
            continue
        sel = {widgets[w["name"]]["parameters"]["text"] for w in p["widgets"]
               if w["name"].startswith("link_") and widgets[w["name"]]["parameters"].get("destinationType") == "lens"}
        for w in p["widgets"]:
            par = widgets[w["name"]]["parameters"] if w["name"].startswith("link_") else {}
            if par.get("destinationType") != "page" or par.get("text") == "?":
                continue
            g = next(g for g in groups if par["text"] in g)
            want = tabs[frozenset((sel - g) | {par["text"]})]
            if par["destinationLink"]["name"] != want:
                print(f"  fixed link {w['name']} on {p['label']} ({par['text']})")
                par = copy.deepcopy(par)
                par["destinationLink"]["name"] = want
                widgets[w["name"] + "_" + p["label"].lower()] = {"type": "link", "parameters": par}
                w["name"] = w["name"] + "_" + p["label"].lower()


def _saql_step(query, label, broadcast=False):
    return {"type": "saql", "label": label, "query": query, "broadcastFacet": broadcast,
            "receiveFacetSource": {"mode": "none", "steps": []}, "selectMode": "single", "useGlobal": True,
            "numbers": [], "strings": [], "groups": [], "visualizationParameters": {"options": {}}}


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
    for name, saql in queries().items():
        steps[name] = _saql_step(saql, name.rsplit("_", 1)[0].replace("_", " ").title())

    # Revenue card
    widgets["text_19"] = _big("revenue_kpi_1")
    widgets["text_13"] = _pill("revenue_kpi_1")
    widgets["text_20"] = _desc("revenue_kpi_1")
    for c in ("chart_8", "chart_9", "chart_10", "chart_11"):    # Revenue Forecast, on the four pages that show it
        _chart(widgets, c, "revenue_forecast_1")
        widgets[c]["parameters"]["tooltip"]["content"]["legend"]["dimensions"] = ["CloseDate_Year~~~CloseDate_Quarter"]
        widgets[c]["parameters"]["tooltip"]["content"]["legend"]["measures"] = ["A"]
        widgets[c]["parameters"]["timeAxis"]["referenceLines"] = []
    _chart(widgets, "chart_12", "products_won_1")               # Products treemap; chart_4 is its tooltip
    _chart(widgets, "chart_4", "products_detail_1")
    widgets["chart_4"]["parameters"]["measureAxis1"]["title"] = "Won"
    widgets["chart_4"]["parameters"]["measureAxis2"]["title"] = "Open"

    # Open Pipeline card
    widgets["text_16"] = _big("pipeline_kpi_1")
    widgets["text_25"] = _pill("pipeline_kpi_1")
    widgets["text_26"] = _desc("pipeline_kpi_1")
    _chart(widgets, "chart_7", "propensity_1")
    widgets["chart_7"]["parameters"]["valueType"] = "none"
    for t in ("text_8", "text_12", "text_14", "text_15"):
        widgets[t] = _rich([("left", [(f"Open opportunities with no activity in {NEGLECT_DAYS}+ days", {"color": MUTED, "size": "12px"})])])
    _chart(widgets, "chart_3", "neglected_1")
    tp = widgets["table_1"]["parameters"]
    tp["step"] = "neglected_detail_1"
    for k in ("headerProperties", "evenRowColor", "oddRowColor"):   # read-only / null in a GET; a POST rejects them
        tp.pop(k, None)

    # Engagement card
    widgets["text_27"] = _rich([("right", [("[Score]", {"size": BIG, "bold": True})])], {"Score": _val("header_1", "Score")}, menu=True)
    widgets["text_28"] = _pill("activity_kpi_1")
    widgets["text_29"] = _rich([("left", [("Accounts with this engagement score are ", {"size": "12px"}),
                                          ("[Outlook]", {"size": "12px", "color": _bind("header_1", "HealthColor"), "bold": True}),
                                          (" to renew in the next 12 months.", {"size": "12px"})])],
                               {"Outlook": _val("header_1", "Outlook")})
    widgets["text_4"] = _stat("Open Cases", "cases_kpi_1", "Total")
    widgets["text_6"] = _stat("Sentiment (1-10)", "cases_kpi_1", "Sentiment")
    widgets["text_7"] = _stat("Escalated", "cases_kpi_1", "Escalated", warn="Warn")
    _chart(widgets, "chart_2", "cases_status_1")
    for t in ("text_17", "text_21", "text_22", "text_23"):
        widgets[t] = _stat("Days Since Last Activity", "activity_kpi_1", "DaysSince")
    widgets["text_18"] = _stat("Overdue Activities", "activity_kpi_1", "Overdue")
    for c in ("chart_5", "chart_6"):
        _chart(widgets, c, "activity_trend_1", {"split": [], "trellis": [], "plots": ["count"],
                                                "dimensionAxis": ["ActivityDate_Year~~~ActivityDate_Month"]},
               theme="light")
        widgets[c]["parameters"]["tooltip"]["content"]["legend"].update(
            {"dimensions": ["ActivityDate_Year~~~ActivityDate_Month"], "measures": ["count"]})

    # Instructions page: AIO's notes, and the account selector for previewing in Analytics Studio
    widgets.update(_instructions())
    widgets["account_select"] = {"type": "listselector", "parameters": {
        "step": SEL, "title": "Account", "displayMode": "filter", "instant": True, "compact": False,
        "exploreLink": False, "showActionMenu": False, "filterStyle": {"titleColor": "#54698d", "valueColor": INK}}}
    ins = next(p for p in layout["pages"] if p["label"] == "Instructions")
    ins["widgets"].append({"name": "account_select", "row": 21, "column": 2, "rowspan": 4, "colspan": 18, "widgetStyle": {}})

    pills = {"text_13": "revenue_kpi_1", "text_25": "pipeline_kpi_1", "text_28": "activity_kpi_1"}
    for page in layout["pages"]:                 # the pill's background follows the direction too
        for w in page["widgets"]:
            if w["name"] in pills:
                w["widgetStyle"]["backgroundColor"] = _bind(pills[w["name"]], "PillBg")

    _check_links(layout, widgets)
    used = {w["name"] for p in layout["pages"] for w in p["widgets"]} | {"chart_4", "table_1"}   # tooltips
    widgets = {k: v for k, v in widgets.items() if k in used}
    return {"steps": steps, "widgets": widgets, "filters": [], "parameters": [], "layouts": [],
            "dataSourceLinksInfo": {"enableAutomaticLinking": False, "excludeRelationships": [], "links": []},
            "widgetStyle": ref["widgetStyle"], "gridLayouts": [layout]}


# ---- run ----------------------------------------------------------------------------------------------------

def _resolve(saql):
    """Dataset names -> '<id>/<versionId>' so /wave/query runs a step's SAQL outside a dashboard."""
    for name in DATASETS:
        if f'load "{name}"' in saql:
            d = A.rest(f"/services/data/v62.0/wave/datasets/{name}")
            saql = saql.replace(f'load "{name}"', f'load "{d["id"]}/{d["currentVersionId"]}"')
    return saql


def _run(saql):
    r = A.rest("/services/data/v62.0/wave/query", "POST", {"query": _resolve(saql)})
    if not isinstance(r, dict) or "results" not in r:
        raise SystemExit(f"the query failed: {json.dumps(r)[:600]}\n{saql}")
    return r["results"]["records"]


def check(account):
    """Run every panel query for one account, resolving the bindings the way the dashboard does."""
    head = _run(queries(account)["header_1"])
    industry = head[0]["Industry"] if head else ""
    peers = _run(queries(account, industry)["peers_1"])
    n = (peers[0]["N"] if peers else 0) or 1
    return {name: _run(saql) for name, saql in queries(account, industry, str(n)).items()}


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
        r = A.rest(f"/services/data/v66.0/wave/dashboards/{dash_id}", "PATCH", body)
        if isinstance(r, dict) and r.get("id"):
            print(f"  updated in place: {dash_id}")
            return dash_id
        print(f"  update failed, details: {json.dumps(r)[:600]}")
        raise SystemExit("The dashboard wasn't updated.")
    r = A.rest("/services/data/v66.0/wave/dashboards", "POST", {**body, "name": "AIO_Account_360"})
    if not isinstance(r, dict) or not r.get("id"):
        raise SystemExit(f"The dashboard wasn't created: {json.dumps(r)[:800]}")
    print(f"  created: {r['id']}")
    return r["id"]


def _featured_account():
    """The account the walkthrough features on its record page (its step 5 picture), if the walkthrough exists."""
    try:
        shots = json.load(open(os.path.join(OUT, "shots.json")))
    except (OSError, ValueError):
        return None
    return next((s["record"][1] for s in shots if (s.get("record") or [None])[0] == "Account"), None)


def run(plan=False, account=None):
    cfg = opt("ACCOUNT360", {})
    account = account or cfg.get("preview_account") or _featured_account()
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
    cp_path = os.path.join(OUT, "account360.json")
    cp = json.load(open(cp_path)) if os.path.exists(cp_path) else {}
    app_id = cp.get("app_id") or _app_id()
    dash_id = _upsert(cp.get("dashboard_id"), app_id)
    cp.update({"app_id": app_id, "dashboard_id": dash_id, "org": C.ORG_ALIAS})
    json.dump(cp, open(cp_path, "w"), indent=1)
    inst = A.sf("org", "display")["instanceUrl"]
    print(f"\nAccount 360 saved: {inst}/analytics/dashboard/{dash_id}")
    print("To put it on the Account page: Lightning App Builder → CRM Analytics Dashboard component → dashboard "
          f"\"{LABEL}\" ({APP_LABEL} app), height about 360 px, title off, filter:\n  {FILTER}")
    try:   # the walkthrough's record-page step reads the dashboard's queries
        from revintel import walkthrough
        print("Walkthrough updated:", walkthrough.build())
    except (Exception, SystemExit) as ex:
        print(f"(walkthrough not rebuilt: {str(ex)[:200]})")
