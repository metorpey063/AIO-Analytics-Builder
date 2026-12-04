"""The rest of the deal lifecycle for a Rev Intel demo: quotes, contracts and projects on the demo's accounts.

    python3 -m revintel <demo> lifecycle            # dry run: what would be created, and the alert counts
    python3 -m revintel <demo> lifecycle --apply    # create them (upsert on Demo_External_ID__c, so reruns update)
    python3 -m revintel <demo> lifecycle --reset    # delete only this demo's lifecycle records (with --apply)

Built from the deals actually in the org, so it follows rolls and adds:
  - Quote on each open deal in a proposal / negotiation / commit stage (Draft early, Presented, Accepted when
    confirmed); about a fifth were sent more than 90 days ago (stale proposals)
  - Contract on each account's latest won deal, owned by the deal's BD rep: Activated, or Awaiting Signature for
    recent wins (some unsigned more than 60 days); 12-month renewal terms put many end dates inside the next year
  - Work Order as the project on each signed contract: some start within 30 days, others later or in progress
These are the objects behind Osmose's alerts (project start in 30 days, contract unsigned after 60 days, contract
expiring in 12 months, stale proposals). Records carry Demo_External_ID__c = {EXT_PREFIX}-LC-{Q|C|W}-...;
the field is created (with field access) on first apply. The Field Service flow that attaches six forms to every
new Work Order is paused while the work orders insert and restored after.
"""

import json
import os
import random
from datetime import date, datetime, timedelta, timezone

from revintel import apply as A
from revintel.config import C, OUT, opt

PAUSE_ON_WORK_ORDER = ["SDO_SFS_Attach_Forms_On_Create"]
OBJS = ["Quote", "Contract", "WorkOrder"]
LATE = {"Negotiations", "Negotiation", "Proposal", "Proposal Sent", "Needs Analysis", "Confirmed Renewal",
        "Verbal Commitment", "At Risk (Contraction)", "At Risk (Timing)"}
CONFIRMED = {"Confirmed Renewal", "Verbal Commitment", "Proposal"}


def _gmt(d):
    return datetime.combine(d, datetime.min.time(), tzinfo=timezone.utc).replace(hour=15).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _program(name):
    """'Red River Valley Power Cooperative – Renewal Dec 2026' -> the account part, for subjects."""
    return name.split(" – ")[0].split(" - ")[0]


def plan(today=None):
    today = today or date.today()
    pre = f"{C.EXT_PREFIX}-LC"
    opps = A.query("SELECT Id, Name, AccountId, Account.Name, OwnerId, StageName, IsClosed, IsWon, CloseDate, Amount, "
                   "Pricebook2Id, Demo_External_ID__c FROM Opportunity WHERE Demo_External_ID__c LIKE "
                   f"'{C.EXT_PREFIX}-%' ORDER BY Demo_External_ID__c")
    q, c, w = [], [], []
    for o in opps:                                          # quotes on open late-stage deals
        if o["IsClosed"] or o["StageName"] not in LATE:
            continue
        rng = random.Random(f"q|{o['Demo_External_ID__c']}")
        close = date.fromisoformat(o["CloseDate"])
        stale = rng.random() < 0.22
        sent = today - timedelta(days=rng.randint(95, 150) if stale else rng.randint(6, 55))
        status = "Accepted" if o["StageName"] in CONFIRMED else ("Draft" if rng.random() < 0.15 else "Presented")
        q.append({"Demo_External_ID__c": f"{pre}-Q-{o['Demo_External_ID__c']}", "OpportunityId": o["Id"],
                  "Name": f"Proposal – {_program(o['Name'])}"[:80], "Status": status, "OwnerId": o["OwnerId"],
                  "ExpirationDate": (max(close, today) + timedelta(days=30)).isoformat(), "CreatedDate": _gmt(sent),
                  "Description": f"Proposal for {o['Name']}"[:255], **({"Pricebook2Id": o["Pricebook2Id"]} if o.get("Pricebook2Id") else {})})
    latest = {}                                             # each account's latest won deal
    for o in opps:
        if o["IsWon"] and (o["AccountId"] not in latest or o["CloseDate"] > latest[o["AccountId"]]["CloseDate"]):
            latest[o["AccountId"]] = o
    for acct, o in sorted(latest.items(), key=lambda kv: kv[1]["Demo_External_ID__c"]):
        rng = random.Random(f"c|{o['Demo_External_ID__c']}")
        won = date.fromisoformat(o["CloseDate"])
        if won > today:
            continue
        age = (today - won).days
        unsigned = age < 120 and rng.random() < (0.55 if age > 60 else 0.35)
        renewal = "Renewal" in o["Name"]
        term = 12 if renewal else rng.choice([12, 24, 36])
        start = won + timedelta(days=rng.randint(10, 25))
        ck = f"{pre}-C-{o['Demo_External_ID__c']}"
        c.append({"Demo_External_ID__c": ck, "AccountId": acct, "OwnerId": o["OwnerId"], "StartDate": start.isoformat(),
                  "ContractTerm": term, "Status": "Draft",   # a contract must be inserted as Draft
                  "CreatedDate": _gmt(won), "Description": f"Contract for {o['Name']}"[:255],
                  "_activate": not unsigned, "_status": "Awaiting Signature" if unsigned else "Activated", "_opp": o["Name"]})
        if unsigned:
            continue
        r = rng.random()                                    # the project behind the signed contract
        if r < 0.38:
            p_start, status = today + timedelta(days=rng.randint(2, 30)), "Scheduled"
        elif r < 0.62:
            p_start, status = today + timedelta(days=rng.randint(31, 75)), "New"
        elif r < 0.85:
            p_start, status = today - timedelta(days=rng.randint(5, 60)), "In Progress"
        else:
            p_start, status = max(start, today - timedelta(days=rng.randint(90, 240))), "Completed"
        w.append({"Demo_External_ID__c": f"{pre}-W-{o['Demo_External_ID__c']}", "AccountId": acct, "OwnerId": o["OwnerId"],
                  "Subject": f"{_program(o['Name'])} – {date(p_start.year, 1, 1).year} field program"[:255],
                  "StartDate": _gmt(p_start), "EndDate": _gmt(p_start + timedelta(days=rng.randint(60, 150))),
                  "Status": status, "CreatedDate": _gmt(max(start, p_start - timedelta(days=45)) if p_start <= today else start),
                  "Description": f"Project for {o['Name']}"[:255]})
    for r in q + c + w:   # a record can't be created in the future (a contract can start after today)
        if r["CreatedDate"][:10] >= today.isoformat():
            r["CreatedDate"] = _gmt(today - timedelta(days=1))
    alerts = {"stale proposals (90+ days)": sum(1 for x in q if x["Status"] == "Presented" and
                                                (today - date.fromisoformat(x["CreatedDate"][:10])).days > 90),
              "contracts unsigned 60+ days": sum(1 for x in c if not x["_activate"] and
                                                 (today - date.fromisoformat(x["CreatedDate"][:10])).days > 60),
              "contracts expiring in 12 months": sum(1 for x in c if x["_activate"] and
                                                     date.fromisoformat(x["StartDate"]) + timedelta(days=30 * x["ContractTerm"]) <= today + timedelta(days=365)),
              "projects starting in 30 days": sum(1 for x in w if today <= date.fromisoformat(x["StartDate"][:10]) <= today + timedelta(days=30))}
    return {"Quote": q, "Contract": c, "WorkOrder": w}, alerts


def _org_token():
    """REST token for crm_upserter: the AIO connection whose org is this demo's sf alias."""
    from connections import load_full_config, load_config, get_sf_token, ReauthRequired
    inst = A.sf("org", "display").get("instanceUrl", "")
    tried = []
    for key, p in load_full_config().get("profiles", {}).items():   # several connections can point at one org
        sfp = p.get("salesforce") or {}
        if inst and inst.rstrip("/") in ((p.get("_token_cache") or {}).get("instance_url", "") + sfp.get("sf_login_url", "")):
            try:
                return get_sf_token(load_config(key), key, allow_browser=False)
            except ReauthRequired:
                tried.append(key)
    raise SystemExit(f"No signed-in AIO connection for {inst} (expired: {tried}); reconnect one on the Connections page")


def _flows(names, version_by_name=None):
    """Pause (version_by_name None) or restore the given record-triggered flows; returns {name: active version}."""
    out = {}
    for n in names:
        r = A.sf("data", "query", "--use-tooling-api", "-q",
                 f"SELECT Id, ActiveVersion.VersionNumber FROM FlowDefinition WHERE DeveloperName = '{n}'")["records"]
        if not r:
            continue
        v = 0 if version_by_name is None else version_by_name.get(n)
        if v is None:
            continue
        out[n] = (r[0].get("ActiveVersion") or {}).get("VersionNumber")
        A.rest(f"/services/data/v64.0/tooling/sobjects/FlowDefinition/{r[0]['Id']}", "PATCH", {"Metadata": {"activeVersionNumber": v}})
    return out


def run(apply=False, reset=False):
    if reset:
        rows = {o: A.query(f"SELECT Id FROM {o} WHERE Demo_External_ID__c LIKE '{C.EXT_PREFIX}-LC-%'") for o in OBJS}
        print("Lifecycle records to delete: " + ", ".join(f"{o} {len(v)}" for o, v in rows.items()))
        if not apply:
            print("Dry run: nothing deleted. Add --apply.")
            return
        for o in ("WorkOrder", "Quote", "Contract"):
            A.bulk("delete", o, [{"Id": r["Id"]} for r in rows[o]], cols=["Id"])
        return
    recs, alerts = plan()
    print(f"Lifecycle for {C.CUSTOMER_LABEL if hasattr(C, 'CUSTOMER_LABEL') else 'the demo'}: "
          + ", ".join(f"{len(v)} {k.lower()}s" for k, v in recs.items()))
    for k, v in alerts.items():
        print(f"  {k}: {v}")
    json.dump({k: v for k, v in recs.items()}, open(os.path.join(OUT, "lifecycle_plan.json"), "w"), indent=1)
    if not apply:
        print("\nDry run: nothing written (plan in out/lifecycle_plan.json). Add --apply.")
        return
    from crm_upserter import ensure_external_id_field
    tok, inst = _org_token()
    for o in OBJS:
        ensure_external_id_field(tok, inst, o, "Demo_External_ID__c", "Demo External ID")
    have = {o: {r["Demo_External_ID__c"] for r in A.query(f"SELECT Demo_External_ID__c FROM {o} "
                                                         f"WHERE Demo_External_ID__c LIKE '{C.EXT_PREFIX}-LC-%'")} for o in OBJS}
    for o in OBJS:   # CreatedDate can only be set on insert: send only what isn't loaded yet
        print(f"  {o}: {len(have[o])} loaded, {sum(1 for r in recs[o] if r['Demo_External_ID__c'] not in have[o])} to add")
        recs[o] = [r for r in recs[o] if r["Demo_External_ID__c"] not in have[o]]
    cols = lambda rows: sorted({k for r in rows for k in r if not k.startswith("_")})
    strip = lambda rows: [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
    A.bulk("upsert", "Quote", strip(recs["Quote"]), ext_id="Demo_External_ID__c", cols=cols(recs["Quote"]))
    A.bulk("upsert", "Contract", strip(recs["Contract"]), ext_id="Demo_External_ID__c", cols=cols(recs["Contract"]))
    # then each contract to its real status (all of this demo's contracts, so a rerun finishes an interrupted one)
    want = {r["Demo_External_ID__c"]: r["_status"] for r in plan()[0]["Contract"]}
    now = {r["Demo_External_ID__c"]: r["Status"] for r in A.query(
        f"SELECT Demo_External_ID__c, Status FROM Contract WHERE Demo_External_ID__c LIKE '{C.EXT_PREFIX}-LC-%'")}
    moves = [{"Demo_External_ID__c": k, "Status": v} for k, v in want.items() if now.get(k) and now[k] != v]
    A.bulk("upsert", "Contract", moves, ext_id="Demo_External_ID__c", cols=["Demo_External_ID__c", "Status"])
    paused = _flows(PAUSE_ON_WORK_ORDER)
    try:
        A.bulk("upsert", "WorkOrder", strip(recs["WorkOrder"]), ext_id="Demo_External_ID__c", cols=cols(recs["WorkOrder"]))
    finally:
        _flows(PAUSE_ON_WORK_ORDER, paused)
        print(f"  restored flows: {paused}")
    print("Done. Run `refresh` so CRM Analytics picks them up (Account 360's lifecycle panel reads them).")


# ── CRM Analytics: the Account Lifecycle dataset and record-page dashboard ──────────────────────────────────────
DATASET, DS_LABEL, DASH_LABEL = "AIO_Account_Lifecycle", "AIO Account Lifecycle", "Account Lifecycle"
FLAGS = {"F_Starting": ("Projects starting in 30 days", 1), "F_Unsigned": ("Contracts unsigned 60+ days", 1),
         "F_Stale": ("Proposals out 90+ days", 2), "F_NoActivity": ("Account untouched 90+ days", 2),
         "F_Expiring": ("Contracts expiring in 12 months", 3)}
COLS = ["AccountId", "Account", "Business_Unit", "Stage", "Item", "Status", "When", "Key_Date", "Days_Out", "Amount", "Owner", "Alert",
        "Priority", "Record_Id"] + list(FLAGS)
NUM = {"Days_Out", "Amount", "Priority"} | set(FLAGS)


def dataset_rows(today=None):
    """One row per open deal, quote, contract and project on the demo's accounts, plus one anchor row per account
    (so an account with nothing due still returns a row: SAQL's group by all returns none on an empty set)."""
    today = today or date.today()
    d = lambda s: date.fromisoformat(s[:10]) if s else None
    rows = []

    def add(acct, name, stage, item, status, key, amount, owner, rid, flag=None):
        r = {c: "" for c in COLS}
        days = (key - today).days if key else ""
        r.update(AccountId=acct, Account=name, Business_Unit=unit_of.get(acct, ""), Stage=stage, Item=item[:120], Status=status or "", Key_Date=key.isoformat() if key else "",
                 When=key.strftime("%b %d, %Y") if key else "", Days_Out=days, Amount=amount or 0, Owner=owner or "",
                 Record_Id=rid, Priority=FLAGS[flag][1] if flag else 9, Alert=FLAGS[flag][0] if flag else "")
        for f in FLAGS:
            r[f] = 1 if f == flag else 0
        rows.append(r)
    bu = bool(opt("BUSINESS_UNITS", None))
    opps = A.query("SELECT Id, Name, AccountId, StageName, CloseDate, Amount, Owner.Name, IsClosed" + (", Business_Unit__c" if bu else "") +
                   f" FROM Opportunity WHERE Demo_External_ID__c LIKE '{C.EXT_PREFIX}-%'")
    from collections import Counter
    unit_of = {}   # the account's business unit: the one most of its deals belong to
    for aid in {o["AccountId"] for o in opps}:
        c = Counter(o.get("Business_Unit__c") for o in opps if o["AccountId"] == aid and o.get("Business_Unit__c"))
        unit_of[aid] = c.most_common(1)[0][0] if c else ""
    ids = sorted({o["AccountId"] for o in opps})
    acc = {}
    for i in range(0, len(ids), 150):
        for a in A.query("SELECT Id, Name, LastActivityDate, Owner.Name FROM Account WHERE Id IN (" + ",".join(f"'{x}'" for x in ids[i:i + 150]) + ")"):
            acc[a["Id"]] = a
    accts = {k: v["Name"] for k, v in acc.items()}
    for aid, a in acc.items():   # the anchor row; an account nobody has touched in 90 days is the alert (Larry's example)
        last = d(a.get("LastActivityDate"))
        add(aid, a["Name"], "0 Account", a["Name"], "", last, 0, (a.get("Owner") or {}).get("Name"), aid,
            "F_NoActivity" if not last or (today - last).days >= 90 else None)
    for o in opps:
        if o["IsClosed"]:
            continue
        add(o["AccountId"], accts.get(o["AccountId"], ""), "1 Opportunity", o["Name"], o["StageName"], d(o["CloseDate"]),
            o.get("Amount"), (o.get("Owner") or {}).get("Name"), o["Id"])
    for q in A.query("SELECT Id, Name, Status, CreatedDate, Opportunity.AccountId, Opportunity.Amount, Owner.Name FROM Quote "
                     f"WHERE Demo_External_ID__c LIKE '{C.EXT_PREFIX}-LC-%'"):
        sent = d(q["CreatedDate"]); acct = (q.get("Opportunity") or {}).get("AccountId")
        flag = "F_Stale" if q["Status"] == "Presented" and (today - sent).days > 90 else None
        add(acct, accts.get(acct, ""), "2 Quote", q["Name"], q["Status"], sent, (q.get("Opportunity") or {}).get("Amount"),
            (q.get("Owner") or {}).get("Name"), q["Id"], flag)
    for c in A.query("SELECT Id, ContractNumber, Status, StartDate, EndDate, CreatedDate, AccountId, Owner.Name, Description FROM Contract "
                     f"WHERE Demo_External_ID__c LIKE '{C.EXT_PREFIX}-LC-%'"):
        created, end = d(c["CreatedDate"]), d(c.get("EndDate"))
        flag = ("F_Unsigned" if c["Status"] == "Awaiting Signature" and (today - created).days > 60 else
                "F_Expiring" if c["Status"] == "Activated" and end and today <= end <= today + timedelta(days=365) else None)
        add(c["AccountId"], accts.get(c["AccountId"], ""), "3 Contract", f"Contract {c['ContractNumber']}", c["Status"],
            created if c["Status"] == "Awaiting Signature" else end, 0, (c.get("Owner") or {}).get("Name"), c["Id"], flag)
    for w in A.query("SELECT Id, WorkOrderNumber, Subject, Status, StartDate, AccountId, Owner.Name FROM WorkOrder "
                     f"WHERE Demo_External_ID__c LIKE '{C.EXT_PREFIX}-LC-%'"):
        start = d(w.get("StartDate"))
        flag = "F_Starting" if start and 0 <= (start - today).days <= 30 and w["Status"] in ("New", "Scheduled") else None
        add(w["AccountId"], accts.get(w["AccountId"], ""), "4 Project", w["Subject"] or w["WorkOrderNumber"], w["Status"], start, 0,
            (w.get("Owner") or {}).get("Name"), w["Id"], flag)
    return rows


def _metadata():
    fields = []
    for c in COLS:
        f = {"fullyQualifiedName": c, "name": c, "label": c.replace("_", " "), "isSystemField": False}
        if c in NUM:
            f.update({"type": "Numeric", "precision": 18, "scale": 0, "defaultValue": "0"})
        elif c == "Key_Date":
            f.update({"type": "Date", "format": "yyyy-MM-dd"})
        else:
            f["type"] = "Text"
        fields.append(f)
    return {"fileFormat": {"charsetName": "UTF-8", "fieldsDelimitedBy": ",", "linesTerminatedBy": "\n", "numberOfLinesToIgnore": 1},
            "objects": [{"connector": "CSV", "fullyQualifiedName": DATASET, "label": DS_LABEL, "name": DATASET, "fields": fields}]}


def dashboard_state():
    import copy, uuid
    from revintel import account360 as P
    ref = json.load(open(P.LAYOUT))
    load = f'q = load "{DATASET}";\n'
    steps = {"kpi_1": P._saql_step(load + "q = group q by all;\nq = foreach q generate " +
                                   ", ".join(f"sum('{f}') as '{f}'" for f in FLAGS) + ";", "Alerts"),
             "lifecycle_1": P._saql_step(load + "q = filter q by 'Stage' != \"0 Account\";\nq = group q by 'Stage';\n"
                                         "q = foreach q generate 'Stage' as 'Key', count() as 'Items';\nq = order q by 'Key' asc;\n"
                                         "q = foreach q generate substr('Key', 3) as 'Stage', 'Items';", "Lifecycle"),
             "actions_1": P._saql_step(load + "q = filter q by 'Alert' != \"\";\n"
                                       "q = foreach q generate 'Alert' as 'Action', 'Item' as 'Item', 'Status' as 'Status', 'When' as 'Date', "
                                       "'Owner' as 'Owner', 'Priority' as 'Priority', 'Days_Out' as 'Days_Out';\n"
                                       "q = order q by ('Priority' asc, 'Days_Out' asc);\nq = limit q 12;\n"
                                       "q = foreach q generate 'Action', 'Item', 'Status', 'Date', 'Owner';", "Next actions")}
    W = {"title": P._rich([("left", [("Account Lifecycle", {"size": "16px", "bold": True})]),
                          ("left", [("Deal, proposal, contract and project for this account, with what needs action first.",
                                     {"size": "12px", "color": P.MUTED})])])}
    for i, (f, (label, _)) in enumerate(FLAGS.items()):
        W[f"stat_{i}"] = P._stat(label, "kpi_1", f)
    chart = copy.deepcopy(ref["widgets"]["chart_3"]); cp = chart["parameters"]
    cp.update(step="lifecycle_1", visualizationType="hbar", columnMap={"dimensionAxis": ["Stage"], "plots": ["Items"], "split": [], "trellis": []})
    cp["tooltip"] = {"content": {"legend": {"showBinLabel": True, "measures": ["Items"], "showNullValues": True, "customizeLegend": True,
                                            "showPercentage": False, "showDimensions": True, "showMeasures": True, "dimensions": ["Stage"]}}}
    cp["title"] = {**cp.get("title", {}), "label": "Where this account's work sits"}
    cp["measureAxis1"] = {**cp.get("measureAxis1", {}), "title": "Records"}
    cp.pop("measureAxis2", None)
    cp["dimensionAxis"] = {**cp.get("dimensionAxis", {}), "showTitle": False}
    W["lifecycle"] = chart
    table = copy.deepcopy(ref["widgets"]["table_1"]); tp = table["parameters"]
    tp.update(step="actions_1", totals=False, columnProperties={})
    for k in ("headerProperties", "evenRowColor", "oddRowColor"):
        tp.pop(k, None)
    W["actions"] = table
    W["actions_title"] = P._rich([("left", [("Next actions", {"size": "14px", "bold": True})])])
    style = {"backgroundColor": "#FFFFFF", "borderColor": "#E6ECF2", "borderEdges": [], "borderRadius": 0, "borderWidth": 1}
    widths = [10, 9, 10, 9, 10]                  # five tiles across the 48-column grid
    cols = [sum(widths[:i]) for i in range(len(widths))]
    pos = [("title", 0, 0, 2, 48)] + [(f"stat_{i}", 2, cols[i], 3, widths[i]) for i in range(len(FLAGS))] + \
          [("lifecycle", 5, 0, 9, 18), ("actions_title", 5, 18, 1, 30), ("actions", 6, 18, 8, 30)]
    layout = {"name": "Default", "numColumns": 48, "pages": [{"label": "Lifecycle", "name": str(uuid.uuid5(uuid.NAMESPACE_URL, DATASET)),
              "navigationHidden": False, "widgets": [{"name": n, "row": r, "column": c, "rowspan": rs, "colspan": cs, "widgetStyle": dict(style)}
                                                      for n, r, c, rs, cs in pos]}]}
    return {"steps": steps, "widgets": W, "filters": [], "parameters": [], "layouts": [],
            "dataSourceLinksInfo": {"enableAutomaticLinking": False, "excludeRelationships": [], "links": []},
            "widgetStyle": ref["widgetStyle"], "gridLayouts": [layout]}


def load_dashboard():
    """Upload the dataset (AIO Account Insights app) and create / update the Account Lifecycle dashboard."""
    import csv, io
    from revintel import account360 as P
    from revintel.ed_dataset import upload_csv
    rows = dataset_rows()
    buf = io.StringIO(); w = csv.DictWriter(buf, fieldnames=COLS, lineterminator="\n"); w.writeheader(); w.writerows(rows)
    app_id = P._app_id()
    container = A.rest(f"/services/data/v62.0/wave/folders/{app_id}").get("name") or P.APP_LABEL.replace(" ", "_")
    upload_csv(DATASET, DS_LABEL, buf.getvalue().encode(), _metadata(), container)
    cp = A.load_cp()
    body = {"label": DASH_LABEL, "state": dashboard_state(), "folder": {"id": app_id},
            "description": "Account lifecycle for the Account record page (AIO). Rebuilt by revintel lifecycle --load."}
    did = cp.get("lifecycle_dashboard")
    r = A.rest(f"/services/data/v66.0/wave/dashboards/{did}", "PATCH", body) if did else \
        A.rest("/services/data/v66.0/wave/dashboards", "POST", {**body, "name": "AIO_Account_Lifecycle"})
    if not isinstance(r, dict) or not r.get("id"):
        raise SystemExit(f"The dashboard wasn't saved: {json.dumps(r)[:800]}")
    cp["lifecycle_dashboard"] = r["id"]; A.save_cp(cp)
    print(f"  dashboard {DASH_LABEL}: {r['id']}  ({sum(1 for x in rows if x['Alert'])} alerts across {len({x['AccountId'] for x in rows})} accounts)")
    print('  Record page: CRM Analytics Dashboard component, dashboard "Account Lifecycle", filter:\n'
          '  {"datasets":{"%s":[{"fields":["AccountId"],"filter":{"operator":"matches","values":["$Id"]}}]}}' % DATASET)
