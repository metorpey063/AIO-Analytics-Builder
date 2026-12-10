"""A Tableau Next semantic model of the Rev Intel demo team's data, for Concierge (the agentic demo).

    python3 -m revintel <demo> agent-model            # dry run: extract the tables, show row counts + the featured account
    python3 -m revintel <demo> agent-model --apply    # load them into the org's model (create it the first time)
    python3 -m revintel <demo> agent-model --reset    # delete the org's model and its streams (every demo shares them)

One model per org, not per customer: "Revenue Intelligence", in a workspace of the same name, on seven Ingest API
streams named aio_ri_{table}_{hash}. Each --apply loads the current demo's data and deletes the rows that aren't
this demo's, and pushes this demo's business preferences, so the model is always the demo being given. Anything a demo
needs is found in the org by name, so another demo (or another SE) reuses it. A model on older columns is deleted
and rebuilt under the same label.

Why its own tables: the org's Sales Insights model reads every team in the org (other demos' reps topped "lowest win
rate"), Data Cloud stores a blank Next Step as '' so "no next step" finds nothing, the CRM stream has none of the
win-likelihood fields, and EAM's peer comparisons and whitespace exist only in the AD_Accounts dataset. So this reads
the demo's own deals (Demo_External_ID__c LIKE '{EXT_PREFIX}%') from CRM and EAM's signals from AD_Accounts, and
denormalizes every dimension a question filters by onto each row. It is a copy: `roll --apply` and `refresh` reload it
(and re-ask the questions) when the demo has one. Checkpoint `out/agent_model.json` caches what was found or created.
"""

import csv
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from datetime import date

from revintel.config import C, DEMO_DIR, opt
from revintel import apply as A

OUT = os.path.join(DEMO_DIR, "out", "agent_model")
PREFIX = "aio_ri"                  # connector schema names: one set of tables per org, shared by every Rev Intel demo
LABEL = "Revenue Intelligence"     # the model and its workspace: not customer-specific, reloaded for whichever demo runs
CP = os.path.join(DEMO_DIR, "out", "agent_model.json")
TODAY = date.today()


# ---- extract --------------------------------------------------------------------------------------------

def _d(v):
    return (v or "")[:10]


def _yn(v):
    return "Yes" if v in (True, "true", "True") else "No"


def _num(v):
    return "" if v in (None, "") else v


def _segments():
    """Territory developer name -> segment label, and owner Id -> segment label (the team's home segment)."""
    by_terr = {s["territory"]: s["label"] for s in C.SEGMENTS.values()}
    by_owner = {C.USERS[s["owner"]]: s["label"] for s in C.SEGMENTS.values() if isinstance(C.USERS.get(s["owner"]), str)}
    return by_terr, by_owner


BU = bool(opt("BUSINESS_UNITS", None))   # the deal's business unit (revintel business-unit), when the demo has them
BU_DIM = ("Business_Unit",) if BU else ()


def _outcome(o):
    if o.get("IsWon"):
        return "Won"
    return "Lost" if o.get("IsClosed") else "Open"


def extract():
    """Read the demo's data and return {table: [row dicts]}."""
    by_terr, by_owner = _segments()
    pre = C.EXT_PREFIX
    opps = A.query(
        "SELECT Id, Name, AccountId, Account.Name, Account.Industry, RecordType.Name, Owner.Name, OwnerId, Owner.Manager.Name, Type, "
        "StageName, ForecastCategoryName, Amount, CloseDate, CreatedDate, IsClosed, IsWon, NextStep, LastActivityDate, "
        "HasOverdueTask, PushCount, Territory2.DeveloperName, Primary_Loss_Reason__c, Secondary_Loss_Reason__c, "
        "Loss_Commentary__c, ATR__c, Product_Churn_ACV__c, Closed_Lost_ATR__c, SDO_Sales_Competitor__c, "
        "Compete_Team_Engaged__c, Quote_Status__c, Decision_Maker_Met__c, Exec_Meeting__c, Timeline_Confirmed__c, "
        "Account_Wins_Past_Year__c, Activities_Last_30_Days__c" + (", Business_Unit__c " if BU else " ") +
        f"FROM Opportunity WHERE Demo_External_ID__c LIKE '{pre}%'")
    if not opps:
        raise SystemExit(f"No opportunities with Demo_External_ID__c LIKE '{pre}%' — run apply first.")
    seg_of_acct = {}
    for o in opps:
        seg = by_terr.get((o.get("Territory2") or {}).get("DeveloperName")) or by_owner.get(o["OwnerId"], "Other")
        seg_of_acct.setdefault(o["AccountId"], seg)
    opp_ids = [o["Id"] for o in opps]
    acct_ids = sorted(seg_of_acct)

    items = []
    for i in range(0, len(opp_ids), 300):
        items += A.query("SELECT Id, OpportunityId, Product2.Name, Product2.Family, TotalPrice, Quantity "
                         f"FROM OpportunityLineItem WHERE OpportunityId IN {A.ids_in(opp_ids[i:i + 300])}")
    prods_of = defaultdict(list)
    for li in items:
        prods_of[li["OpportunityId"]].append((li["Product2"]["Name"], li["TotalPrice"] or 0))

    deals = []
    for o in opps:
        acct = o.get("Account") or {}
        out = _outcome(o)
        ps = sorted(prods_of[o["Id"]], key=lambda p: -p[1])
        days = (TODAY - date.fromisoformat(o["LastActivityDate"])).days if o.get("LastActivityDate") else ""
        deals.append({
            "Record_Id": o["Id"], "Opportunity_Name": o["Name"], "Account_Name": acct.get("Name", ""),
            "Account_Id": o["AccountId"], "Segment": seg_of_acct[o["AccountId"]], "Owner": (o.get("Owner") or {}).get("Name", ""),
            "Owner_Manager": ((o.get("Owner") or {}).get("Manager") or {}).get("Name", ""),
            "Opportunity_Type": o.get("Type") or "", "Record_Type": (o.get("RecordType") or {}).get("Name", ""),
            "Is_Renewal": "Yes" if (o.get("RecordType") or {}).get("Name") == C.RENEWAL_RECORD_TYPE or "Renewal" in o["Name"] else "No",
            "Stage": o["StageName"], "Forecast_Category": o.get("ForecastCategoryName") or "",
            "Outcome": out, "Is_Closed": _yn(o["IsClosed"]), "Is_Won": _yn(o["IsWon"]),
            "Amount": _num(o.get("Amount")), "Close_Date": _d(o["CloseDate"]), "Created_Date": _d(o["CreatedDate"]),
            "Next_Step": o.get("NextStep") or "", "Has_Next_Step": "Yes" if (o.get("NextStep") or "").strip() else "No",
            "Last_Activity_Date": _d(o.get("LastActivityDate")), "Days_Since_Last_Activity": days,
            "Has_Overdue_Task": _yn(o.get("HasOverdueTask")), "Push_Count": _num(o.get("PushCount")),
            "Primary_Loss_Reason": o.get("Primary_Loss_Reason__c") or "", "Secondary_Loss_Reason": o.get("Secondary_Loss_Reason__c") or "",
            "Loss_Commentary": o.get("Loss_Commentary__c") or "", "ATR": o.get("ATR__c") or 0,
            "Product_Churn_ACV": o.get("Product_Churn_ACV__c") or 0, "Closed_Lost_ATR": o.get("Closed_Lost_ATR__c") or 0,
            "Competitor": o.get("SDO_Sales_Competitor__c") or "", "Compete_Team_Engaged": _yn(o.get("Compete_Team_Engaged__c")),
            "Quote_Status": o.get("Quote_Status__c") or "", "Decision_Maker_Met": _yn(o.get("Decision_Maker_Met__c")),
            "Executive_Meeting": _yn(o.get("Exec_Meeting__c")), "Timeline_Confirmed": _yn(o.get("Timeline_Confirmed__c")),
            "Account_Wins_Past_Year": _num(o.get("Account_Wins_Past_Year__c")),
            "Activities_Last_30_Days": _num(o.get("Activities_Last_30_Days__c")),
            "Primary_Product": ps[0][0] if ps else "", "Products": "; ".join(p for p, _ in ps),
            **({"Business_Unit": o.get("Business_Unit__c") or ""} if BU else {}),
            "Won_Flag": int(out == "Won"), "Lost_Flag": int(out == "Lost"), "Closed_Flag": int(out != "Open"),
            "Open_Flag": int(out == "Open"), "_owner_id": o["OwnerId"],
        })
    deal_of = {d["Record_Id"]: d for d in deals}

    deal_products = []
    for li in items:
        d = deal_of[li["OpportunityId"]]
        deal_products.append({
            "Record_Id": li["Id"], "Opportunity_Name": d["Opportunity_Name"], "Account_Name": d["Account_Name"],
            "Segment": d["Segment"], "Owner": d["Owner"], "Opportunity_Type": d["Opportunity_Type"], "Is_Renewal": d["Is_Renewal"], "Stage": d["Stage"],
            "Outcome": d["Outcome"], "Close_Date": d["Close_Date"], "Product_Name": li["Product2"]["Name"],
            "Product_Family": li["Product2"].get("Family") or "", "Line_Amount": _num(li.get("TotalPrice")),
            "Quantity": _num(li.get("Quantity")), "_account_id": d["Account_Id"],
        })

    # A product dropped at a won renewal is a $0 line on it; its churn is what the account paid at the last win before
    last = {}
    for dp in sorted(deal_products, key=lambda x: x["Close_Date"]):
        key = (dp["_account_id"], dp["Product_Name"])
        amt = float(dp["Line_Amount"] or 0)
        dropped = dp["Is_Renewal"] == "Yes" and dp["Outcome"] == "Won" and amt == 0 and last.get(key, 0) > 0
        dp["Dropped_At_Renewal"] = _yn(dropped)
        dp["Dropped_ACV"] = last.get(key, 0) if dropped else 0
        if dp["Outcome"] == "Won" and amt > 0:
            last[key] = amt

    return {"deals": deals, "deal_products": deal_products, **_service(acct_ids, seg_of_acct, opp_ids, deal_of),
            **_quota(deals), **_eam(acct_ids, seg_of_acct, deals, deal_products), **_lifecycle(seg_of_acct)}


LIFECYCLE_STAGE = {"0 Account": "Account", "1 Opportunity": "Deal", "2 Quote": "Proposal", "3 Contract": "Contract", "4 Project": "Project"}


def _lifecycle(seg_of_acct):
    """The account lifecycle (revintel lifecycle): open deals, proposals, contracts and projects with each one's key
    date and alert, so "what's coming up in the next 45 days?" has an answer. Empty when the demo has no lifecycle."""
    from revintel import lifecycle
    try:
        if not A.query(f"SELECT Id FROM Contract WHERE Demo_External_ID__c LIKE '{C.EXT_PREFIX}-LC-%' LIMIT 1"):
            return {}
    except RuntimeError:   # no Demo_External_ID__c on Contract: lifecycle never ran in this org
        return {}
    rows = []
    for r in lifecycle.dataset_rows(TODAY):
        stage = LIFECYCLE_STAGE.get(r["Stage"], r["Stage"])
        if stage == "Account" and not r["Alert"]:
            continue
        rows.append({"Record_Id": r["Record_Id"], "Account_Name": r["Account"], "Segment": seg_of_acct.get(r["AccountId"], "Other"),
                     **({"Business_Unit": r.get("Business_Unit", "")} if BU else {}), "Owner": r["Owner"],
                     "Lifecycle_Stage": stage, "Item": r["Item"], "Status": r["Status"], "Key_Date": r["Key_Date"],
                     "Days_Out": r["Days_Out"], "Amount": r["Amount"], "Alert": r["Alert"] or "None",
                     "Has_Alert": "Yes" if r["Alert"] else "No", "Item_Count": 1})
    return {"lifecycle": rows}


def _service(acct_ids, seg_of_acct, opp_ids, deal_of):
    """Support cases and activities (tasks + events) on the demo's accounts."""
    cases, acts = [], []
    for i in range(0, len(acct_ids), 300):
        ids = A.ids_in(acct_ids[i:i + 300])
        cases += A.query("SELECT Id, CaseNumber, Subject, Status, Priority, Origin, Type, IsEscalated, IsClosed, CreatedDate, "
                         f"ClosedDate, AccountId, Account.Name, Account.Owner.Name FROM Case WHERE AccountId IN {ids}")
        acts += [dict(t, _kind="Task") for t in A.query(
            "SELECT Id, Subject, Status, IsClosed, ActivityDate, WhatId, Owner.Name, AccountId, Account.Name, Who.Name "
            f"FROM Task WHERE AccountId IN {ids}")]
        acts += [dict(e, _kind="Event", IsClosed=True, Status="Completed") for e in A.query(
            "SELECT Id, Subject, ActivityDate, WhatId, Owner.Name, AccountId, Account.Name, Who.Name "
            f"FROM Event WHERE AccountId IN {ids}")]
    case_rows = [{
        "Record_Id": c["Id"], "Case_Number": c["CaseNumber"], "Subject": c.get("Subject") or "",
        "Account_Name": (c.get("Account") or {}).get("Name", ""), "Segment": seg_of_acct.get(c["AccountId"], "Other"),
        "Account_Owner": ((c.get("Account") or {}).get("Owner") or {}).get("Name", ""), "Status": c.get("Status") or "",
        "Priority": c.get("Priority") or "", "Origin": c.get("Origin") or "", "Case_Type": c.get("Type") or "",
        "Is_Escalated": _yn(c.get("IsEscalated")), "Is_Closed": _yn(c.get("IsClosed")),
        "Created_Date": _d(c["CreatedDate"]), "Closed_Date": _d(c.get("ClosedDate")),
        "Escalated_Flag": int(bool(c.get("IsEscalated"))), "Open_Flag": int(not c.get("IsClosed")),
    } for c in cases]
    act_rows = []
    for a in acts:
        due = a.get("ActivityDate")
        overdue = (not a["IsClosed"]) and bool(due) and date.fromisoformat(due) < TODAY
        deal = deal_of.get(a.get("WhatId"))
        act_rows.append({
            "Record_Id": a["Id"], "Activity_Type": "Call / Meeting" if a["_kind"] == "Event" else "Task",
            "Subject": a.get("Subject") or "", "Account_Name": (a.get("Account") or {}).get("Name", ""),
            "Segment": seg_of_acct.get(a.get("AccountId"), "Other"), "Opportunity_Name": deal["Opportunity_Name"] if deal else "",
            "Owner": (a.get("Owner") or {}).get("Name", ""), "Contact_Name": (a.get("Who") or {}).get("Name", ""),
            "Activity_Date": _d(due), "Status": a.get("Status") or "", "Is_Closed": _yn(a["IsClosed"]),
            "Is_Overdue": _yn(overdue), "Days_Overdue": (TODAY - date.fromisoformat(due)).days if overdue else 0,
            "Overdue_Flag": int(overdue), "Activity_Count": 1,
        })
    return {"cases": case_rows, "activities": act_rows}


def _quota(deals):
    """One row per team member per quota month: quota, closed-won and open pipeline closing that month."""
    owners = {d["_owner_id"]: d["Owner"] for d in deals}
    rows = A.query("SELECT QuotaOwnerId, StartDate, QuotaAmount, ForecastingTypeId FROM ForecastingQuota "
                   f"WHERE QuotaOwnerId IN {A.ids_in(owners)} AND QuotaAmount != null")
    if not rows:
        return {"quota": []}
    ftype = Counter(r["ForecastingTypeId"] for r in rows).most_common(1)[0][0]   # one forecast type, no double counting
    won, pipe = defaultdict(float), defaultdict(float)
    for d in deals:
        key = (d["_owner_id"], d["Close_Date"][:7])
        if d["Outcome"] == "Won":
            won[key] += float(d["Amount"] or 0)
        elif d["Outcome"] == "Open":
            pipe[key] += float(d["Amount"] or 0)
    out = {}
    for r in rows:
        if r["ForecastingTypeId"] != ftype:
            continue
        key = (r["QuotaOwnerId"], r["StartDate"][:7])
        out[key] = {"Record_Id": f"{r['QuotaOwnerId']}_{key[1]}", "Owner": owners[r["QuotaOwnerId"]],
                    "Quota_Month": r["StartDate"][:10], "Quota": r["QuotaAmount"],
                    "Closed_Won": round(won[key], 2), "Open_Pipeline": round(pipe[key], 2)}
    return {"quota": sorted(out.values(), key=lambda r: (r["Owner"], r["Quota_Month"]))}


EAM_FIELDS = {   # AD_Accounts field -> column (EAM's account signals and its peer-cohort averages)
    "Engagement.Score": "Engagement_Score", "Engagement.Health": "Engagement_Health", "Product.Health": "Product_Health",
    "Activity.Health": "Activity_Health", "Spend.Health": "Spend_Health", "Cluster_Value": "Cluster",
    "ProductsPurchased": "Products_Purchased", "Cohort_Product.AVG_ProductsPurchased": "Peer_Avg_Products_Purchased",
    "WinRateByRow": "Win_Rate_Pct", "Cohort_WinRate.AVG_WinRateByRow": "Peer_Avg_Win_Rate_Pct",
    "SumOpenAmount": "Open_Pipeline", "Cohort_Pipeline.AVG_SumOpenAmount": "Peer_Avg_Open_Pipeline",
    "ClosedWonYTD": "Closed_Won_YTD", "Cohort_YTDSpend.AVG_YTD.AccountYTDClosedWon": "Peer_Avg_Closed_Won_YTD",
    "DaysSinceLastActivity": "Days_Since_Last_Activity", "OpenActivities": "Open_Activities",
}


def _saql(q):
    d = A.rest("/services/data/v62.0/wave/datasets/AD_Accounts")
    q = q.replace('load "AD_Accounts"', f'load "{d["id"]}/{d["currentVersionId"]}"')
    r = A.rest("/services/data/v62.0/wave/query", "POST", {"query": q})
    if not isinstance(r, dict) or "results" not in r:
        raise SystemExit(f"AD_Accounts query failed: {json.dumps(r)[:500]}")
    return r["results"]["records"]


def _eam(acct_ids, seg_of_acct, deals, deal_products):
    """EAM account signals (AD_Accounts) + an account x product whitespace table from the won deals."""
    gen = ", ".join(f"'{f}' as '{c}'" for f, c in EAM_FIELDS.items())
    ids = ", ".join(f'"{a}"' for a in acct_ids)
    recs = _saql(f'q = load "AD_Accounts"; q = filter q by \'Id\' in [{ids}]; '
                 f"q = foreach q generate 'Id' as 'Id', 'Name' as 'Name', 'Industry' as 'Industry', 'Type' as 'Type', {gen}; "
                 f"q = limit q 5000;")
    owned, open_on, owner_of = defaultdict(dict), defaultdict(set), {}
    for d in deals:
        owner_of.setdefault(d["Account_Id"], d["Owner"])
    # products bought = won line items (what EAM's Products Purchased counts)
    names = {p["name"]: p.get("label", p["name"]) for p in C.PRODUCTS.values()}
    for dp in deal_products:
        acct, outcome, amt = dp["_account_id"], dp["Outcome"], float(dp["Line_Amount"] or 0)
        label = names.get(dp["Product_Name"], dp["Product_Name"])
        if outcome == "Won":
            owned[acct][label] = owned[acct].get(label, 0) + amt
        elif outcome == "Open":
            open_on[acct].add(label)
    accounts = []
    for r in recs:
        row = {"Record_Id": r["Id"], "Account_Name": r.get("Name", ""), "Segment": seg_of_acct.get(r["Id"], "Other"),
               "Owner": owner_of.get(r["Id"], ""), "Industry": r.get("Industry") or "", "Account_Type": r.get("Type") or ""}
        for c in EAM_FIELDS.values():
            row[c] = _num(r.get(c))
        row["Cluster"] = f"Cluster {int(row['Cluster'])}" if row["Cluster"] != "" else ""   # a group, not a quantity
        pp, peer = row["Products_Purchased"], row["Peer_Avg_Products_Purchased"]
        row["Product_Gap_vs_Peers"] = round(float(peer) - float(pp), 2) if pp != "" and peer != "" else ""
        row["Products_Owned"] = "; ".join(sorted(owned[r["Id"]]))
        row["Products_Not_Owned"] = "; ".join(sorted(set(names.values()) - set(owned[r["Id"]])))
        accounts.append(row)
    seg_n = Counter(a["Segment"] for a in accounts)
    seg_own = Counter((a["Segment"], p) for a in accounts for p in owned[a["Record_Id"]])
    white = []
    for a in accounts:
        for code, p in C.PRODUCTS.items():
            label = p.get("label", p["name"])
            have = label in owned[a["Record_Id"]]
            white.append({
                "Record_Id": f"{a['Record_Id']}_{code}", "Account_Name": a["Account_Name"], "Segment": a["Segment"],
                "Owner": a["Owner"], "Product_Name": label, "Product_Family": p.get("family", ""),
                "Owned": _yn(have), "Open_Opportunity": _yn(label in open_on[a["Record_Id"]]),
                "Whitespace": _yn(not have and label not in open_on[a["Record_Id"]]),
                "Won_Amount": round(owned[a["Record_Id"]].get(label, 0), 2), "List_Price": p.get("list", ""),
                "Peer_Ownership_Pct": round(100 * seg_own[(a["Segment"], label)] / seg_n[a["Segment"]], 1),
                "Owned_Flag": int(have), "Whitespace_Flag": int(not have and label not in open_on[a["Record_Id"]]),
            })
    return {"eam_accounts": accounts, "whitespace": white}


# ---- tables -> CSV + field types -------------------------------------------------------------------------

TABLES = {   # table -> (label, description for Concierge, time field for its metrics)
    "deals": ("Deals", "One row per opportunity of the sales team: owner, segment, stage, outcome, amount, close date, "
              "next step, last activity, loss reasons and the win-likelihood inputs.", "Close_Date"),
    "deal_products": ("Deal Products", "One row per product line on an opportunity, with the deal's owner, segment, "
                      "outcome and close date.", "Close_Date"),
    "cases": ("Support Cases", "One row per support case on the team's accounts, with escalation and status.", "Created_Date"),
    "activities": ("Activities", "One row per task, call or meeting on the team's accounts, with overdue status.", "Activity_Date"),
    "quota": ("Quota Attainment", "One row per sales rep per month: quota, closed-won amount and open pipeline closing "
              "that month.", "Quota_Month"),
    "eam_accounts": ("Account Health", "One row per account: Einstein Account Management engagement score, health, "
                     "cluster, products purchased and the averages of similar (peer) accounts.", None),
    "whitespace": ("Account Whitespace", "One row per account and product: whether the account owns it, has it on an "
                   "open deal, or it is whitespace, and how many peer accounts in the segment own it.", None),
    "lifecycle": ("Account Lifecycle", "One row per open deal, proposal, contract and project on the team's accounts (and "
                  "each account untouched 90+ days), with its key date and any alert.", "Key_Date"),
}


def _type(col, values):
    if col.endswith("_Date") or col == "Quota_Month":
        return "Date"
    vals = [v for v in values if v not in ("", None)]
    if col != "Record_Id" and vals and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
        return "Number"
    return "Text"


def schema(tables):
    """{table: [(column, dataType)]} — internal `_` columns dropped."""
    out = {}
    for t, rows in tables.items():
        cols = [c for c in (rows[0] if rows else {}) if not c.startswith("_")]
        out[t] = [(c, _type(c, [r.get(c) for r in rows])) for c in cols]
    return out


def write(tables):
    os.makedirs(OUT, exist_ok=True)
    paths = {}
    for t, cols in schema(tables).items():
        paths[t] = os.path.join(OUT, f"{t}.csv")
        with open(paths[t], "w", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow([c for c, _ in cols])
            for r in tables[t]:
                w.writerow([r.get(c, "") for c, _ in cols])
    return paths


def summary(tables):
    feat = json.load(open(os.path.join(DEMO_DIR, "out", "featured.json"))) if os.path.exists(
        os.path.join(DEMO_DIR, "out", "featured.json")) else {}
    acct = feat.get("account")
    for t, rows in tables.items():
        print(f"  {TABLES[t][0]:<20} {len(rows):>5} rows")
    if acct:
        print(f"\n  {acct}:")
        for d in tables["deals"]:
            if d["Account_Name"] == acct and d["Outcome"] == "Open":
                print(f"    open deal {d['Opportunity_Name']}: {d['Stage']}, ${d['Amount']}, closes {d['Close_Date']}, "
                      f"next step '{d['Has_Next_Step']}', overdue task {d['Has_Overdue_Task']}, competitor {d['Competitor'] or '-'}")
        for a in tables["eam_accounts"]:
            if a["Account_Name"] == acct:
                print(f"    EAM: engagement {a['Engagement_Score']} ({a['Engagement_Health']}), products {a['Products_Purchased']} "
                      f"vs peers {a['Peer_Avg_Products_Purchased']}, not owned: {a['Products_Not_Owned']}")
        print(f"    escalated cases: {sum(c['Escalated_Flag'] for c in tables['cases'] if c['Account_Name'] == acct)}")
    lost = Counter()
    for dp in tables["deal_products"]:
        if dp["Outcome"] == "Lost" and dp["Close_Date"][:4] == str(TODAY.year):
            lost[(dp["Owner"], dp["Product_Name"])] += float(dp["Line_Amount"] or 0)
    print("\n  top lost product lines this year:", [(o, p, round(v)) for (o, p), v in lost.most_common(3)])


# ---- run --------------------------------------------------------------------------------------------------

def run(apply=False, reset_=False, profile=None):
    if reset_:
        return reset(profile)
    tables = extract()
    paths = write(tables)
    print(f"Extracted {len(tables)} tables to {OUT}")
    summary(tables)
    if not apply:
        print("\nDry run. Add --apply to load the tables into Data Cloud and build the model.")
        return
    load_and_build(tables, paths, profile)


# ---- load: one Ingest API stream per table ------------------------------------------------------------------

def _cp():
    return json.load(open(CP)) if os.path.exists(CP) else {"streams": {}, "sdm": None, "semantic": {}, "jobs": {}}


def _save(cp):
    json.dump(cp, open(CP, "w"), indent=1)


def _org(profile):
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, root)
    from salesinsights.deploy import _Org
    if not profile:
        from revintel.agent import _profile_for_org
        profile, _ = _profile_for_org()
    return _Org(profile)


def _sig(cols):
    return hashlib.sha1(json.dumps(cols).encode()).hexdigest()[:6]


def _pages(org, path, key):
    """Every item of a paged Data Cloud / semantic list (follows nextPageUrl)."""
    out, url = [], path
    for _ in range(100):
        r = org.req("GET", url)
        if not r.ok:
            break
        j = r.json()
        out += j.get(key, [])
        nxt = j.get("nextPageUrl")
        if not nxt or not j.get(key):
            break
        url = nxt.split("/services/data/", 1)[-1]
    return out


def _streams(org, cp, cols_of):
    """One stream per table, shared by every demo in the org: the schema name is fixed by the columns
    (aio_ri_{table}_{hash}), so a demo finds the stream another demo (or another SE) created and loads into it."""
    import time
    cid, cuuid = org.sf["connector_sf_id"], org.sf["connector_uuid_name"]
    existing = {s["name"] for s in org.req("GET", f"v62.0/ssot/connections/{cid}/schema").json().get("schemas", [])}
    in_org = None
    for t, cols in cols_of.items():
        sig = _sig(cols)
        name = _schema_names(cols_of)[t]
        have = cp["streams"].get(t)
        if have and have["schema"] == name:
            continue
        if have:   # columns changed: a schema can't be edited, so the table gets a new stream (the model was dropped first)
            r = org.req("DELETE", f"v62.0/ssot/data-streams/{have['stream']}?shouldDeleteDataLakeObject=true")
            print(f"  {t} columns changed: deleted stream {have['stream']} ({r.status_code})")
            cp["streams"].pop(t)
            _save(cp)
        if in_org is None:
            in_org = _pages(org, "v62.0/ssot/data-streams?limit=200", "dataStreams")
        pat = re.compile(rf"_{re.escape(name)}_[0-9A-F]{{8}}$")   # streams are named {connector}_{schema}_{HASH8}
        found = next((d for d in in_org if pat.search(d.get("name", ""))), None)
        if found:
            cp["streams"][t] = {"schema": name, "stream": found["name"], "dlo": found["dataLakeObjectInfo"]["name"], "sig": sig}
            _save(cp)
            print(f"  stream {found['name']} (already in the org)")
            continue
        if name not in existing:   # same columns = same schema name, so a retry reuses it (schemas can't be edited)
            body = {"schemas": [{"name": name, "label": name, "schemaType": "IngestApi",
                                 "fields": [{"name": c, "label": c, "dataType": dt} for c, dt in cols]}]}
            r = org.req("PUT", f"v62.0/ssot/connections/{cid}/schema", body)
            if not r.ok:
                raise SystemExit(f"schema {name}: {r.status_code} {r.text[:300]}")
            time.sleep(3)
        payload = {"name": name, "label": name, "datasource": cuuid[:10], "datastreamType": "INGESTAPI",
                   "connectorInfo": {"connectorType": "IngestApi", "connectorDetails": {"name": cuuid, "events": [name]}},
                   "dataLakeObjectInfo": {"label": name, "category": "Other", "dataspaceInfo": [{"name": "default"}],
                                          "dataLakeFieldInputRepresentations": [{"name": "Record_Id", "label": "Record_Id",
                                                                                 "dataType": "Text", "isPrimaryKey": True}],
                                          "eventDateTimeFieldName": "", "recordModifiedFieldName": ""}, "mappings": []}
        r = org.req("POST", "v62.0/ssot/data-streams", payload)
        if r.status_code not in (200, 201):
            raise SystemExit(f"stream {name}: {r.status_code} {r.text[:300]}")
        j = r.json(); j = j[0] if isinstance(j, list) else j
        cp["streams"][t] = {"schema": name, "stream": j["name"], "dlo": j["dataLakeObjectInfo"]["name"], "sig": sig}
        _save(cp)
        print(f"  stream {j['name']}")
    for t, s in cp["streams"].items():
        for _ in range(60):
            st = org.req("GET", f"v62.0/ssot/data-streams/{s['stream']}").json().get("dataLakeObjectInfo", {}).get("status")
            if st == "ACTIVE":
                break
            time.sleep(10)
        else:
            raise SystemExit(f"{s['stream']} never reached ACTIVE")


def _stale_ids(org, dlo, keep):
    """Record_Ids in the table that the current demo didn't load (another customer's rows, or records since deleted)."""
    r = org.req("POST", "v64.0/ssot/query-sql", {"sql": f'SELECT "Record_Id__c" FROM "{dlo}" LIMIT 500000'})
    if not r.ok:
        print(f"  couldn't read {dlo} to clear old rows: {r.status_code} {r.text[:200]}")
        return []
    return [row[0] for row in r.json().get("data", []) if row and row[0] not in keep]


def _ingest(org, cp, paths):
    """Upsert every table (by Record_Id) and wait for the jobs: questions asked before JobComplete see partial data."""
    import time
    import aio_http as requests
    dch, dtok, ddom = org.dc()
    jobs = {}
    for t, path in paths.items():
        r = None
        for _ in range(8):   # a new schema takes 15-30s to reach the Bulk API after ACTIVE
            r = requests.post(f"https://{ddom}/api/v1/ingest/jobs", headers=dch,
                              json={"object": cp["streams"][t]["schema"], "sourceName": org.sf["ingestion_connector_name"],
                                    "operation": "upsert"})
            if r.status_code not in (404, 409):
                break
            time.sleep(15)
        if not r.ok:
            raise SystemExit(f"ingest job {t}: {r.status_code} {r.text[:300]}")
        jid = r.json()["id"]
        up = requests.put(f"https://{ddom}/api/v1/ingest/jobs/{jid}/batches",
                          headers={"Authorization": f"Bearer {dtok}", "Content-Type": "text/csv"}, data=open(path, "rb").read())
        if not up.ok:
            raise SystemExit(f"ingest upload {t}: {up.status_code} {up.text[:300]}")
        requests.patch(f"https://{ddom}/api/v1/ingest/jobs/{jid}", headers=dch, json={"state": "UploadComplete"}).raise_for_status()
        jobs[t] = jid
    cp["jobs"] = jobs
    _save(cp)
    print(f"  {len(jobs)} ingest jobs submitted; waiting for them")
    pending = dict(jobs)
    for _ in range(120):
        for t, jid in list(pending.items()):
            st = requests.get(f"https://{ddom}/api/v1/ingest/jobs/{jid}", headers=dch).json().get("state")
            if st in ("JobComplete", "Failed", "Aborted"):
                print(f"  {t}: {st}")
                pending.pop(t)
        if not pending:
            break
        time.sleep(15)
    if pending:
        print(f"  still loading after 30 min: {', '.join(pending)} (the model is built; answers fill in as rows land)")
        return
    # One model per org: delete what isn't this demo's (the previous customer's rows), so answers are about this team only
    for t, path in paths.items():
        keep = {row["Record_Id"] for row in csv.DictReader(open(path))}
        stale = _stale_ids(org, cp["streams"][t]["dlo"], keep)
        if not stale:
            continue
        r = requests.post(f"https://{ddom}/api/v1/ingest/jobs", headers=dch,
                          json={"object": cp["streams"][t]["schema"], "sourceName": org.sf["ingestion_connector_name"],
                                "operation": "delete"})
        if not r.ok:
            print(f"  {t}: couldn't clear {len(stale)} old rows ({r.status_code} {r.text[:200]})"); continue
        jid = r.json()["id"]
        requests.put(f"https://{ddom}/api/v1/ingest/jobs/{jid}/batches", headers={"Authorization": f"Bearer {dtok}",
                     "Content-Type": "text/csv"}, data=("Record_Id\n" + "\n".join(stale) + "\n").encode())
        requests.patch(f"https://{ddom}/api/v1/ingest/jobs/{jid}", headers=dch, json={"state": "UploadComplete"})
        print(f"  {t}: clearing {len(stale)} rows that aren't this demo's")


# ---- the semantic model ----------------------------------------------------------------------------------

SEM = "v66.0"
DO_API = {t: TABLES[t][0].replace(" ", "_") for t in TABLES}   # Deals, Deal_Products, Support_Cases, ...
AVG_COLS = ("Score", "Pct", "Days_", "Peer_", "Product_Gap", "Products_Purchased", "Open_Activities", "Push_Count",
            "Account_Wins", "Activities_Last")

COL_DESC = {   # what Concierge needs to know about the less obvious columns
    "Outcome": "Open, Won or Lost.", "Segment": "The sales team (territory segment) the account belongs to.",
    "Business_Unit": "The business unit the deal's largest product belongs to.",
    "Owner": "The sales rep who owns the record.", "Has_Next_Step": "Yes when the opportunity has a Next Step written; No when blank.",
    "Is_Renewal": "Yes for renewal opportunities.", "Has_Overdue_Task": "Yes when an open task on the deal is past due.",
    "Product_Churn_ACV": "Annual value of products the customer dropped at a won renewal (churn even though the renewal was won).",
    "Closed_Lost_ATR": "Available-to-renew amount lost when a renewal closed lost.", "ATR": "Available-to-renew amount of a renewal.",
    "Competitor": "The competitor on the deal.", "Engagement_Score": "Einstein Account Management engagement score, 0-100.",
    "Products_Purchased": "Number of products the account has bought.",
    "Peer_Avg_Products_Purchased": "Average products purchased by similar (peer cohort) accounts.",
    "Product_Gap_vs_Peers": "Peer average products purchased minus this account's; higher means more under-penetrated.",
    "Whitespace": "Yes when the account has not bought the product and has no open deal for it.",
    "Peer_Ownership_Pct": "Percent of accounts in the same segment that own the product.",
    "Dropped_At_Renewal": "Yes when the customer dropped this product at a won renewal (the line went to $0).",
    "Dropped_ACV": "What the customer paid for the dropped product at its previous win: the churn from dropping it.",
    "Is_Overdue": "Yes for an open task past its due date.", "Is_Escalated": "Yes when the case is escalated.",
    "Lifecycle_Stage": "Deal, Proposal, Contract, Project or Account: where the item sits in the account lifecycle.",
    "Key_Date": "The item's date: a deal's close date, the day a proposal was sent, the day an unsigned contract was sent or a signed contract's end date, a project's start date, an account's last activity.",
    "Days_Out": "Days from today to the Key Date (negative when it has passed).",
    "Alert": "The call to action on the item: Projects starting in 30 days, Contracts unsigned 60+ days, Proposals out 90+ days, Account untouched 90+ days, Contracts expiring in 12 months, or None.",
}


def _label(c):
    return c.replace("_Pct", " %").replace("_", " ")


def data_objects(cols_of, cp):
    dos = []
    for t, cols in cols_of.items():
        dims, meas = [], []
        for c, dt in cols:
            f = {"apiName": c, "dataObjectFieldName": f"{c}__c", "label": _label(c), "description": COL_DESC.get(c, _label(c)),
                 "isPrimaryKey": c == "Record_Id", "isQueryable": "Queryable", "isVisible": c != "Record_Id",
                 "overriddenProperties": [], "semanticDataType": "None", "sortOrder": "Ascending"}
            if dt == "Number":
                f.update({"dataType": "Number", "displayCategory": "Continuous", "decimalPlace": 2, "directionality": "Up",
                          "aggregationType": "Average" if any(k in c for k in AVG_COLS) else "Sum",
                          "sentiment": "SentimentTypeNone", "shouldTreatNullsAsZeros": False})
                meas.append(f)
            else:
                f.update({"dataType": dt, "displayCategory": "Continuous" if dt == "Date" else "Discrete"})
                dims.append(f)
        dos.append({"apiName": DO_API[t], "label": TABLES[t][0], "description": TABLES[t][1],
                    "dataObjectName": cp["streams"][t]["dlo"], "dataObjectType": "Dlo", "filters": [],
                    "isQueryable": "Queryable", "overriddenProperties": [], "shouldIncludeAllFields": False,
                    "tableType": "Standard", "semanticDimensions": dims, "semanticMeasurements": meas})
    return dos


def _if(do, cond, val):
    return f"SUM(IF {cond} THEN {val} ELSE 0 END)".replace("[D].", f"[{do}].")


D, P, S, AC, Q, E, W, LC = (DO_API[t] for t in ("deals", "deal_products", "cases", "activities", "quota", "eam_accounts", "whitespace", "lifecycle"))
CALCS = [   # (apiName, label, expression, description, sentiment)
    ("Open_Pipeline_clc", "Open Pipeline", _if(D, "[D].[Outcome] = 'Open'", f"[{D}].[Amount]"), "Amount of open opportunities.", "Up"),
    ("Closed_Won_Amount_clc", "Closed Won Amount", _if(D, "[D].[Outcome] = 'Won'", f"[{D}].[Amount]"), "Bookings: amount of won opportunities.", "Up"),
    ("Closed_Lost_Amount_clc", "Closed Lost Amount", _if(D, "[D].[Outcome] = 'Lost'", f"[{D}].[Amount]"), "Amount of lost opportunities.", "Down"),
    ("Win_Rate_clc", "Win Rate", f"SUM([{D}].[Won_Flag]) / SUM([{D}].[Closed_Flag])", "Share of closed opportunities that were won (0-1).", "Up"),
    ("Average_Deal_Size_clc", "Average Deal Size", _if(D, "[D].[Outcome] = 'Won'", f"[{D}].[Amount]") + f" / SUM([{D}].[Won_Flag])",
     "Average amount of won opportunities.", "Up"),
    ("Renewal_Churn_clc", "Renewal Churn", _if(D, "[D].[Is_Renewal] = 'Yes' AND [D].[Outcome] <> 'Open'",
                                              f"[{D}].[Product_Churn_ACV] + [{D}].[Closed_Lost_ATR]"),
     "Churn: products dropped at won renewals plus ATR of lost renewals.", "Down"),
    ("Commit_Forecast_clc", "Commit Forecast", _if(D, "[D].[Outcome] = 'Open' AND [D].[Forecast_Category] = 'Commit'", f"[{D}].[Amount]"),
     "Open amount in the Commit forecast category.", "Up"),
    ("Best_Case_Forecast_clc", "Best Case Forecast", _if(D, "[D].[Outcome] = 'Open' AND [D].[Forecast_Category] = 'Best Case'", f"[{D}].[Amount]"),
     "Open amount in the Best Case forecast category.", "Up"),
    ("Open_Deals_No_Next_Step_clc", "Open Deals With No Next Step", _if(D, "[D].[Outcome] = 'Open' AND [D].[Has_Next_Step] = 'No'", "1"),
     "Count of open opportunities with a blank Next Step.", "Down"),
    ("Lost_Product_Amount_clc", "Lost Product Amount", _if(P, "[D].[Outcome] = 'Lost'", f"[{P}].[Line_Amount]"), "Product line amount on lost deals.", "Down"),
    ("Won_Product_Amount_clc", "Won Product Amount", _if(P, "[D].[Outcome] = 'Won'", f"[{P}].[Line_Amount]"), "Product line amount on won deals.", "Up"),
    ("Dropped_Product_ACV_clc", "Dropped Product ACV", f"SUM([{P}].[Dropped_ACV])",
     "Annual value of products customers dropped at a won renewal.", "Down"),
    ("Escalated_Cases_clc", "Escalated Cases", f"SUM([{S}].[Escalated_Flag])", "Number of escalated support cases.", "Down"),
    ("Open_Cases_clc", "Open Cases", f"SUM([{S}].[Open_Flag])", "Number of open support cases.", "Down"),
    ("Overdue_Activities_clc", "Overdue Activities", f"SUM([{AC}].[Overdue_Flag])", "Number of open tasks past due.", "Down"),
    ("Quota_Amount_clc", "Quota", f"SUM([{Q}].[Quota])", "Sales quota amount.", "Up"),
    ("Quota_Attainment_clc", "Quota Attainment", f"SUM([{Q}].[Closed_Won]) / SUM([{Q}].[Quota])", "Closed-won amount divided by quota (0-1).", "Up"),
    ("Average_Engagement_Score_clc", "Average Engagement Score", f"AVG([{E}].[Engagement_Score])", "Average EAM engagement score of accounts.", "Up"),
    ("Whitespace_Products_clc", "Whitespace Products", f"SUM([{W}].[Whitespace_Flag])", "Count of account-product pairs not bought and not on an open deal.", "Up"),
    ("Lifecycle_Items_clc", "Lifecycle Items", f"SUM([{LC}].[Item_Count])", "Count of deals, proposals, contracts and projects (by Key Date).", "Up"),
]

METRICS = [   # (calc, time table, time field, dimensions, label)
    ("Open_Pipeline_clc", D, "Close_Date", ("Owner", "Segment", "Stage", "Is_Renewal", "Forecast_Category", "Primary_Product") + BU_DIM, "Open Pipeline"),
    ("Closed_Won_Amount_clc", D, "Close_Date", ("Owner", "Segment", "Is_Renewal", "Primary_Product", "Opportunity_Type") + BU_DIM, "Bookings"),
    ("Win_Rate_clc", D, "Close_Date", ("Owner", "Segment", "Is_Renewal", "Competitor", "Primary_Product") + BU_DIM, "Win Rate"),
    ("Renewal_Churn_clc", D, "Close_Date", ("Segment", "Owner", "Account_Name", "Primary_Loss_Reason") + BU_DIM, "Renewal Churn"),
    ("Commit_Forecast_clc", D, "Close_Date", ("Owner", "Segment"), "Commit Forecast"),
    ("Escalated_Cases_clc", S, "Created_Date", ("Account_Name", "Segment", "Account_Owner", "Priority"), "Escalated Cases"),
    ("Overdue_Activities_clc", AC, "Activity_Date", ("Owner", "Account_Name", "Segment"), "Overdue Activities"),
    ("Quota_Attainment_clc", Q, "Quota_Month", ("Owner",), "Quota Attainment"),
    ("Lifecycle_Items_clc", LC, "Key_Date", ("Lifecycle_Stage", "Alert", "Owner", "Account_Name", "Segment") + BU_DIM, "Lifecycle Items"),
]


def business_preferences(names):
    """Concierge instructions: what the team's jargon means in this model. One rule per line, '# ' prefixed."""
    churn = C.PRODUCTS[C.CHURN_PRODUCT]["label"]
    lines = [
        f"This model holds only {names['leader']}'s sales team at {C.CUSTOMER_LABEL}: every rep, deal, case and account in it belongs to that team.",
        f"The person asking is either {names['culprit']} (a rep) or {names['leader']} (the sales leader). 'My deals', 'my renewals', 'my opportunities' and 'my accounts' mean Owner = '{names['culprit']}'. 'My team' or 'our team' means everyone in this model ({names['leader']}'s whole team); 'my teams' means the Segments. Never ask who is asking.",
        "'Team' or 'segment' means Segment; 'rep', 'seller' or 'owner' means Owner. Each segment is led by one rep.",
        "'Churn' means the Renewal Churn metric: product churn ACV on won renewals plus closed-lost ATR on lost renewals. Rank teams and reps by it, highest first.",
        f"A renewal can be won and still churn: dropping a product such as {churn} at renewal shows up in Product Churn ACV, not as a lost deal.",
        "'Last 12 months' or 'this year' for churn and bookings means the trailing 12 months of Close Date unless the user names a calendar or fiscal period.",
        "'No next step' means Has Next Step = 'No' on an open deal (Outcome = 'Open'). Never treat a blank Next Step as present.",
        "'At risk' or 'needs attention' for an open renewal means any of: Has Next Step = 'No', Has Overdue Task = 'Yes', or Days Since Last Activity over 30. List the deals with which signals they have.",
        "Open pipeline means every open deal whatever its close date. 'This year' or 'this quarter' for pipeline means open deals closing in that whole period, including dates still ahead; never only the part before today.",
        "'Pipeline' means the Open Pipeline metric (open deals by Close Date); 'bookings' or 'closed won' means the Bookings metric. When both are asked, answer each with its own metric in one reply.",
        "Win rate is the Win Rate metric: won deals divided by closed deals. Report it as a percentage.",
        "'Dropped at renewal' or 'which products churned' means Deal Products with Dropped At Renewal = 'Yes'; total Dropped ACV by Product Name, highest first.",
        "To compare one account with similar accounts, read that account's row in Account Health and show it next to its peer columns: Products Purchased vs Peer Avg Products Purchased, Engagement Score and Engagement Health, Win Rate % vs Peer Avg Win Rate %, Open Pipeline vs Peer Avg Open Pipeline. No grouping is needed.",
        "For 'which product' questions on deals use Deal Products (Product Name, Line Amount); a deal can have several products.",
        "'Similar accounts', 'peers' or 'compared with similar accounts' means the Peer Avg columns in Account Health (EAM's peer cohort). 'Under-penetrated' means the highest Product Gap vs Peers.",
        "'Not bought', 'whitespace' or 'what should we sell' means Account Whitespace with Whitespace = 'Yes'. Rank products by Peer Ownership % (what similar accounts already buy), highest first.",
        "Account health or engagement means Account Health: Engagement Score (0-100, low is bad) and the Health columns.",
        "For forecasts use Forecast Category on open deals: Commit Forecast and Best Case Forecast metrics, by Owner.",
        "'Coming up', 'what's next', 'due soon' or 'in the next N days' means Account Lifecycle rows with Key Date from today to N days ahead (deals closing, contracts ending, projects starting), plus every row whose Alert is not 'None' (overdue calls to action). Group by Lifecycle Stage and list each item with its Account Name, Owner and Key Date, soonest first.",
        "'Calls to action', 'alerts' or 'what needs my attention' across proposals, contracts and projects means Account Lifecycle rows with Has Alert = 'Yes'; count them by Alert.",
        # EAM's Days Since Last Activity isn't blank on an account with no activity at all (Palouse read 20, 2026-12-09)
        "'Untouched', 'not touched', 'no activity' or 'gone quiet' for N days means Account Lifecycle rows whose Alert is 'Account untouched 90+ days' (no activity logged, or the last one more than 90 days ago). Do not use the account health Days Since Last Activity for this: it is EAM's engagement measure and is not blank when an account has no activity.",
        *([f"'Business unit', 'BU' or a unit's name ({', '.join(opt('BUSINESS_UNITS', {}).get('units', []))}) means Business Unit on Deals."] if BU else []),
        "Quota attainment is the Quota Attainment metric (closed won divided by quota) in Quota Attainment, by Owner and Quota Month.",
        "Escalated cases are Is Escalated = 'Yes' in Support Cases; use them as service risk on an account.",
        f"When asked why churn is high, look at Primary Loss Reason, Has Next Step, Days Since Last Activity and Product Churn ACV by product. {names['counter']}'s segment is the healthy benchmark.",
        "Always lead with the answer and the numbers, then the supporting detail. Never open with a question back to the user; pick the most likely reading and say which you used.",
    ]
    return "\n".join(f"# {l}" for l in lines)


def _calc_body(api, label, expr, desc, direction):
    return {"apiName": api, "label": label, "description": desc, "aggregationType": "UserAgg", "dataType": "Number",
            "decimalPlace": 2, "directionality": direction, "displayCategory": "Continuous", "expression": expr,
            "filters": [], "isOverrideBase": False, "isVisible": True, "level": "AggregateFunction",
            "overriddenProperties": [], "semanticDataType": "None",
            "sentiment": "SentimentTypeUpIsGood" if direction == "Up" else "SentimentTypeUpIsBad"}


def _metric_body(calc, table, tfield, dims, label, sentiment):
    refs = [{"tableFieldReference": {"fieldApiName": d, "tableApiName": table}} for d in dims]
    types = ["TrendChangeAlert", "BottomContributors", "ConcentratedContributionAlert", "TopDrivers", "TopDetractors", "CurrentTrend"]
    return {"apiName": calc.replace("_clc", "_mtc"), "label": label, "aggregationType": "UserAgg", "filters": [],
            "isCumulative": False, "isGoalEditingBlocked": False, "isQueryable": "Queryable",
            "measurementReference": {"calculatedFieldApiName": calc},
            "timeDimensionReference": {"tableFieldReference": {"fieldApiName": tfield, "tableApiName": table}},
            "timeGrains": ["Day", "Week", "Month", "Quarter", "Year"], "additionalDimensions": refs,
            "insightsSettings": {"insightTypes": [{"enabled": True, "type": t} for t in types],
                                 "insightsDimensionsReferences": refs, "sentiment": sentiment,
                                 "singularNoun": "", "pluralNoun": ""}}


def _schema_names(cols_of):
    return {t: f"{PREFIX}_{t}_{_sig(cols)}" for t, cols in cols_of.items()}


def _tables_tag(cols_of):
    """Written into the model's description: which tables it reads, so a demo can tell whether the model in the org fits."""
    # a short hash: the description has a small limit (an apostrophe counts as &#39;, so none in it)
    return "AIO tables " + hashlib.sha1(",".join(sorted(_schema_names(cols_of).values())).encode()).hexdigest()[:8]


def _find_model(org, cols_of):
    """The org's shared model (by label). A model on other tables (older columns) is deleted, so it's rebuilt
    (before the old streams go: a stream a model reads can't be deleted)."""
    tag = _tables_tag(cols_of)
    for m in _pages(org, f"{SEM}/ssot/semantic/models?limit=200", "items"):
        if m.get("label") != LABEL or "revintel agent-model" not in (m.get("description") or ""):
            continue
        if tag in (m.get("description") or ""):
            return {"apiName": m["apiName"], "id": m["id"], "label": LABEL}
        r = org.req("DELETE", f"{SEM}/ssot/semantic/models/{m['apiName']}")
        print(f"  model {m['apiName']} reads older tables: deleted to rebuild it ({r.status_code})")
    return None


def _workspace(org, cp):
    """The model in its own workspace, so it's on the Tableau Next home page."""
    ws = next((w for w in _pages(org, f"{SEM}/tableau/workspaces?limit=200", "workspaces") if w.get("label") == LABEL), None)
    if not ws:
        r = org.req("POST", f"{SEM}/tableau/workspaces", {"label": LABEL, "description": "Revenue Intelligence for Tableau "
                    "Next Concierge: the current Rev Intel demo's team (AIO revintel agent-model)."})
        if not r.ok:
            print(f"  workspace: FAILED {r.status_code} {r.text[:200]}"); return
        ws = r.json()
    cp["workspace"] = {"name": ws["name"], "label": LABEL}
    _save(cp)
    assets = org.req("GET", f"{SEM}/tableau/workspaces/{ws['name']}/assets").json()
    have = {a.get("name") for a in (assets.get("workspaceAssets") or assets.get("assets") or [])} if isinstance(assets, dict) else set()
    if cp["sdm"]["apiName"] in have:
        print(f"  workspace {ws['name']} (model already in it)"); return
    for body in ({"assetId": cp["sdm"]["id"], "assetType": "SemanticModel", "assetUsageType": "Referenced"},   # the GET shape
                 {"assetApiName": cp["sdm"]["apiName"], "assetType": "SemanticModel", "assetUsageType": "Referenced"}):
        r = org.req("POST", f"{SEM}/tableau/workspaces/{ws['name']}/assets", body)
        if r.ok:
            print(f"  workspace {ws['name']}: model added"); return
    print(f"  workspace {ws['name']}: couldn't add the model ({r.status_code} {r.text[:200]}); add it in the UI")


def build(org, cp, cols_of, names):
    label = LABEL
    if not cp["sdm"]:
        body = {"label": label, "description": "Sales team of the current Rev Intel demo, for Concierge. Reloaded per demo by AIO "
                                               f"(revintel agent-model). {_tables_tag(cols_of)}",
                "dataspace": "default", "semanticDataObjects": data_objects(cols_of, cp),
                "businessPreferences": business_preferences(names)}
        r = org.req("POST", f"{SEM}/ssot/semantic/models", body)
        if not r.ok:
            raise SystemExit(f"SDM: {r.status_code} {r.text[:600]}")
        cp["sdm"] = {"apiName": r.json()["apiName"], "id": r.json()["id"], "label": label}
        cp["semantic"] = {}
        _save(cp)
        print(f"  model {cp['sdm']['apiName']}")
    base = f"{SEM}/ssot/semantic/models/{cp['sdm']['apiName']}"
    sent = {c[0]: c[4] for c in CALCS}
    fails = {}
    missing = [DO_API[t] for t in TABLES if t not in cp["streams"]]   # e.g. no lifecycle in this demo
    skip = {c[0] for c in CALCS if any(f"[{do}]" in c[2] for do in missing)}
    for api, lab, expr, desc, direction in CALCS:
        if cp["semantic"].get(api) or api in skip:
            continue
        r = org.req("POST", f"{base}/calculated-measurements", _calc_body(api, lab, expr, desc, direction))
        if r.ok or "already exists" in r.text:
            cp["semantic"][api] = True
        else:
            fails[api] = f"{r.status_code} {r.text[:300]}"
    for calc, table, tfield, dims, lab in METRICS:
        key = calc.replace("_clc", "_mtc")
        if cp["semantic"].get(key) or calc in fails or calc in skip:
            continue
        s = "SentimentTypeUpIsGood" if sent[calc] == "Up" else "SentimentTypeUpIsBad"
        r = org.req("POST", f"{base}/metrics?minorVersion=12", _metric_body(calc, table, tfield, dims, lab, s))
        if r.ok or "already exists" in r.text:
            cp["semantic"][key] = True
        else:
            fails[key] = f"{r.status_code} {r.text[:300]}"
    _save(cp)
    print(f"  {sum(cp['semantic'].values())}/{len(CALCS) + len(METRICS)} calcs and metrics")
    _push_preferences(org, cp, names)
    # Agents built in Agentforce Studio find models through the org's Data Q&A index: they need the org feature (Data Cloud
    # Setup -> Feature Manager -> Data Q&A Indexing and Semantic Enrichments, no API) or answer error 11002 "not currently
    # indexed". Concierge and the older Analytics and Visualization agent don't use the index. agentEnabled is set too.
    r = org.req("PATCH", f"{SEM}/ssot/semantic/models/{cp['sdm']['apiName']}", {"agentEnabled": True})
    print(f"  enabled for agents: {'yes' if r.ok and r.json().get('agentEnabled') else 'FAILED ' + str(r.status_code)}")
    _workspace(org, cp)
    for k, v in fails.items():
        print(f"  FAILED {k}: {v}")
    if fails:
        raise SystemExit("Some calcs/metrics failed; fix and rerun --apply (it resumes).")


def _push_preferences(org, cp, names):
    """Send the current business preferences (the create body only sets them once), through the Tableau Next MCP."""
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web-ui"))
    from mcp_client import MCPClient
    mcp = MCPClient(org.cfg)
    if not mcp.available:
        print("  business preferences: set at create only (this connection has no Tableau Next MCP)")
        return
    mcp.authenticate()
    mcp.initialize()
    r = mcp.update_business_preferences(cp["sdm"]["apiName"], business_preferences(names))
    print(f"  business preferences: {'FAILED ' + str(r)[:200] if isinstance(r, dict) and r.get('isError') else 'updated'}")


def load_and_build(tables, paths, profile):
    from revintel.agent import _names
    org = _org(profile)
    cp = _cp()
    cols_of = schema(tables)
    print(f"Loading into {org.inst} ({org.profile})")
    cp["sdm"] = _find_model(org, cols_of)   # the org's model, if it reads these tables (else deleted first, rebuilt below)
    if not cp["sdm"]:
        cp["semantic"] = {}
    _save(cp)
    _streams(org, cp, cols_of)
    _ingest(org, cp, paths)
    build(org, cp, cols_of, _names())
    print(f"\nDone. Ask it: python3 -m revintel {os.path.relpath(DEMO_DIR)} agent --sdm {cp['sdm']['apiName']}")


def reset(profile):
    """Delete the model, then the streams (and their DLOs) this created. Nothing else."""
    cp = _cp()
    org = _org(profile)
    if cp.get("sdm"):
        r = org.req("DELETE", f"{SEM}/ssot/semantic/models/{cp['sdm']['apiName']}")
        print(f"  model {cp['sdm']['apiName']}: {r.status_code}")
        if r.ok or r.status_code == 404:
            cp["sdm"], cp["semantic"] = None, {}
    for t, s in list(cp["streams"].items()):
        r = org.req("DELETE", f"v62.0/ssot/data-streams/{s['stream']}?shouldDeleteDataLakeObject=true")
        print(f"  stream {s['stream']}: {r.status_code}")
        if r.ok or r.status_code == 404:
            cp["streams"].pop(t)
    _save(cp)


def refresh_after(what):
    """Run by `roll --apply` and `refresh` when this demo has the model: reload it (CRM tables change with a roll,
    EAM's with a refresh), then ask the questions again so the walkthrough's answers match. Never fails the caller."""
    if not os.path.exists(CP) or not (_cp().get("sdm") or _cp().get("streams")):
        return
    try:
        print(f"\nRefreshing the Concierge model after {what}")
        tables = extract()
        load_and_build(tables, write(tables), None)
        from revintel import agent
        agent.run()
    except BaseException as ex:   # the roll / refresh already wrote: report, don't fail
        print(f"(Concierge model refresh skipped: {str(ex)[:200]})")
