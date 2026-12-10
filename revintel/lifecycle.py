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


def _featured(opps, today, pre, have):
    """The featured account (out/featured.json, written by `walkthrough`) gets its full lifecycle, so the record page
    the demo opens shows most alerts at once: the contract the open renewal replaces (ending near the renewal's
    close), an unsigned contract on another recent win with its project starting in 12 days (work about to start
    on a contract nobody has signed), and an unanswered multi-year option on the renewal, sent 100 days ago.
    Each piece is skipped when the account's deals don't support it."""
    f = os.path.join(OUT, "featured.json")
    feat = json.load(open(f)) if os.path.exists(f) else {}
    mine = [o for o in opps if o["AccountId"] == feat.get("account_id")]
    deal = next((o for o in mine if o["Demo_External_ID__c"] == feat.get("opp_ext") and not o["IsClosed"]), None)
    won = sorted((o for o in mine if o["IsWon"] and date.fromisoformat(o["CloseDate"]) <= today), key=lambda o: o["CloseDate"])
    q, c, w = [], [], []
    if not deal or not won:
        return q, c, w
    acct, owner, program = deal["AccountId"], deal["OwnerId"], _program(deal["Name"])
    prior = next((o for o in reversed(won) if "Renewal" in o["Name"]), None)
    if prior:   # the current term: ends the day after the renewal is due
        start = date.fromisoformat(prior["CloseDate"]) + timedelta(days=15)
        c.append({"Demo_External_ID__c": f"{pre}-C-{prior['Demo_External_ID__c']}", "AccountId": acct, "OwnerId": owner,
                  "StartDate": start.isoformat(), "ContractTerm": 12, "Status": "Draft", "CreatedDate": _gmt(date.fromisoformat(prior["CloseDate"])),
                  "Description": f"Contract for {prior['Name']}"[:255], "_activate": True, "_status": "Activated", "_opp": prior["Name"]})
    recent = next((o for o in reversed(won) if o is not prior and 60 < (today - date.fromisoformat(o["CloseDate"])).days < 120
                   and f"{pre}-C-{o['Demo_External_ID__c']}" not in have), None)
    if recent:   # won 2-4 months ago, still unsigned, and its field work is booked anyway
        won_on = date.fromisoformat(recent["CloseDate"])
        c.append({"Demo_External_ID__c": f"{pre}-C-{recent['Demo_External_ID__c']}", "AccountId": acct, "OwnerId": owner,
                  "StartDate": (won_on + timedelta(days=20)).isoformat(), "ContractTerm": 12, "Status": "Draft",
                  "CreatedDate": _gmt(won_on), "Description": f"Contract for {recent['Name']}"[:255],
                  "_activate": False, "_status": "Awaiting Signature", "_opp": recent["Name"]})
        p_start = today + timedelta(days=12)
        w.append({"Demo_External_ID__c": f"{pre}-W-{recent['Demo_External_ID__c']}", "AccountId": acct, "OwnerId": owner,
                  "Subject": f"{program} – add-on pole inspection program"[:255], "StartDate": _gmt(p_start),
                  "EndDate": _gmt(p_start + timedelta(days=90)), "Status": "Scheduled", "CreatedDate": _gmt(today - timedelta(days=20)),
                  "Description": f"Project for {recent['Name']}"[:255]})
    q.append({"Demo_External_ID__c": f"{pre}-Q2-{deal['Demo_External_ID__c']}", "OpportunityId": deal["Id"],
              "Name": f"Proposal (3-year option) – {program}"[:80], "Status": "Presented", "OwnerId": owner,
              "ExpirationDate": (date.fromisoformat(deal["CloseDate"]) + timedelta(days=30)).isoformat(),
              "CreatedDate": _gmt(today - timedelta(days=100)), "Description": f"Multi-year option for {deal['Name']}"[:255],
              **({"Pricebook2Id": deal["Pricebook2Id"]} if deal.get("Pricebook2Id") else {})})
    return q, c, w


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
    fq, fc, fw = _featured(opps, today, pre, {r["Demo_External_ID__c"] for r in q + c + w})
    q, c, w = q + fq, c + fc, w + fw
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


def _work_order_moves(today=None):
    """Puts each demo work order back to its planned status. Org jobs rewrite them: the SDO's Field Service Weekly
    Refresh (Sundays 6 AM ET) moved 8 of them, Red River's kick-off among them, to In Progress on 2026-12-06.
    A project planned as New or Scheduled whose start date has passed is In Progress, as it would be for real."""
    today = today or date.today()
    want = {r["Demo_External_ID__c"]: r["Status"] for r in plan(today)[0]["WorkOrder"]}
    moves = []
    for w in A.query(f"SELECT Demo_External_ID__c, Status, StartDate FROM WorkOrder WHERE Demo_External_ID__c LIKE '{C.EXT_PREFIX}-LC-%'"):
        status = want.get(w["Demo_External_ID__c"])
        if status in ("New", "Scheduled") and w.get("StartDate") and w["StartDate"][:10] <= today.isoformat():
            status = "In Progress"
        if status and status != w["Status"]:
            moves.append({"Demo_External_ID__c": w["Demo_External_ID__c"], "Status": status})
    print(f"  work orders back to their planned status: {len(moves)}")
    return moves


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
        A.bulk("upsert", "WorkOrder", _work_order_moves(), ext_id="Demo_External_ID__c", cols=["Demo_External_ID__c", "Status"])
    finally:
        _flows(PAUSE_ON_WORK_ORDER, paused)
        print(f"  restored flows: {paused}")
    print("Done. Run `lifecycle --load` to rebuild the Account Lifecycle dataset from these records (no `refresh` needed:\n"
          "no Data Sync or recipe reads them), and `agent-model --apply` for Concierge. The digest reads them live.")


# ── CRM Analytics: the Account Lifecycle dataset and record-page dashboard ──────────────────────────────────────
DATASET, DS_LABEL, DASH_LABEL = "AIO_Account_Lifecycle", "AIO Account Lifecycle", "Account Lifecycle"
FLAGS = {"F_Starting": ("Projects starting in 30 days", 1), "F_Unsigned": ("Contracts unsigned 60+ days", 1),
         "F_Stale": ("Proposals out 90+ days", 2), "F_NoActivity": ("Account untouched 90+ days", 2),
         "F_Expiring": ("Contracts expiring in 12 months", 3)}
# The table's signal (a coloured dot reads at a glance; table cell colours can't be set over the API) and how to
# say each alert's timing
SIGNAL = {"F_Starting": "🔵 Project kick-off", "F_Unsigned": "🔴 Unsigned contract", "F_Stale": "🟠 Stale proposal",
          "F_NoActivity": "🟠 Quiet account", "F_Expiring": "🟢 Renewal coming"}
COLS = ["AccountId", "Account", "Business_Unit", "Stage", "Item", "Status", "When", "Key_Date", "Days_Out", "Amount", "Owner", "Alert",
        "Priority", "Record_Id", "Signal", "Timing", "Milestone"] + list(FLAGS)
NUM = {"Days_Out", "Amount", "Priority"} | set(FLAGS)


def _timing(flag, days):
    """'Starts in 5 days', 'Waiting 118 days': the alert's clock in words (days = key date - today)."""
    if not flag:
        return ""
    if days == "":
        return "Never touched"
    n = abs(days)
    span = f"{n} day{'s' if n != 1 else ''}" if n < 120 else f"{round(n / 30.4)} months"
    return {"F_Starting": f"Starts in {span}" if days else "Starts today", "F_Unsigned": f"Waiting {span}",
            "F_Stale": f"Sent {span} ago", "F_NoActivity": f"No touch in {span}", "F_Expiring": f"Ends in {span}"}[flag]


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
        r["Signal"], r["Timing"] = SIGNAL.get(flag, ""), _timing(flag, days)
        r["Milestone"] = COMING.get(stage, "")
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


# The dashboard's look (CRMA_BUILD_PLAYBOOK §5, §10): a navy header, alert tiles that tint when the account has
# that alert and read "All clear" when it doesn't, the lifecycle as a path of stage cards, what's coming up by month,
# and the next actions worst first with a coloured dot.
NAVY, INK, MUTED, QUIET, PAGE = "#032D60", "#181818", "#5C6B80", "#AEB8C4", "#F3F5F8"
TILES = [   # flag, icon, short label (one line at the record page's width), colour, tint, what to do
    ("F_Unsigned", "✍️", "Unsigned 60+ days", "#B50E03", "#FDECEA", "Chase the signature"),
    ("F_Starting", "🚧", "Starting in 30 days", "#0B5CAB", "#EAF2FD", "Book the kick-off"),
    ("F_Stale", "📄", "Proposals 90+ days", "#A35A00", "#FDF4DC", "Follow up or re-quote"),
    ("F_NoActivity", "💤", "No touch 90+ days", "#A35A00", "#FDF4DC", "Log a touch this week"),
    ("F_Expiring", "🔁", "Renewing in 12 mo", "#2E844A", "#EAF6EE", "Open the renewal"),
]
STAGES = [   # dataset Stage, card title, border (also the chart's Milestone colour, set in the dataset XMD), title colour
    ("1 Opportunity", "DEALS", "#8C51F9", "#7036D9"), ("2 Quote", "PROPOSALS", "#5867E8", "#3F4DC4"),
    ("3 Contract", "CONTRACTS", "#1972DA", "#1565C0"), ("4 Project", "PROJECTS", "#77ABE4", "#3B7DC4"),
]
COMING = {"1 Opportunity": "Deals close", "3 Contract": "Contracts end", "4 Project": "Projects start"}   # Milestone
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _steps():
    from revintel import account360 as P
    load = f'q = load "{DATASET}";\n'
    total = " + ".join(f"sum('{f}')" for f in FLAGS)
    kpi = []
    for f, _, _, color, tint, hint in TILES:
        on = f"sum('{f}') > 0"
        kpi += [f"sum('{f}') as '{f}'", f'(case when {on} then "{color}" else "{QUIET}" end) as \'C_{f}\'',
                f'(case when {on} then "{tint}" else "#FFFFFF" end) as \'B_{f}\'',
                f'(case when {on} then "{hint}" else "All clear" end) as \'H_{f}\'']
    kpi += [f'(case when {total} > 1 then number_to_string({total}, "0") + " items need action" '
            f'when {total} == 1 then "1 item needs action" else "Nothing needs action" end) as \'TotalText\'',
            f'(case when {total} > 0 then "#FFB75D" else "#91DB8B" end) as \'C_Total\'',
            'date_to_string(now(), "MMM dd, yyyy") as \'AsOf\'']
    flag = lambda cond: f"(case when {cond} then 1 else 0 end)"
    stage = lambda s: f"'Stage' == \"{s}\""
    status = lambda *vals: "(" + " || ".join(f"'Status' == \"{x}\"" for x in vals) + ")"
    amount = lambda s: f"(case when {stage(s)} then 'Amount' else 0 end)"
    cols = [f"{flag(stage('1 Opportunity'))} as 'O'", f"{amount('1 Opportunity')} as 'OA'",
            f"{flag(stage('2 Quote'))} as 'Q'", f"{flag(stage('2 Quote') + ' && ' + status('Accepted'))} as 'QAcc'",
            f"{amount('2 Quote')} as 'QA'",
            f"{flag(stage('3 Contract'))} as 'C'", f"{flag(stage('3 Contract') + ' && ' + status('Activated'))} as 'CAct'",
            f"{flag(stage('4 Project'))} as 'P'", f"{flag(stage('4 Project') + ' && ' + status('In Progress'))} as 'PIn'",
            f"{flag(stage('4 Project') + ' && ' + status('New', 'Scheduled'))} as 'PUp'"]
    n = lambda x: f"number_to_string(sum('{x}'), \"0\")"
    txt = lambda t: f'" {t}"'
    subs = [("O", P._money("sum('OA')") + " + " + txt("open pipeline")),
            ("Q", f"{n('QAcc')} + {txt('accepted · ')} + " + P._money("sum('QA')")),
            ("C", f"{n('CAct')} + {txt('active · ')} + number_to_string(sum('C') - sum('CAct'), \"0\") + {txt('awaiting signature')}"),
            ("P", f"{n('PIn')} + {txt('in progress · ')} + {n('PUp')} + {txt('upcoming')}")]
    stages = (load + "q = foreach q generate " + ", ".join(cols) + ";\nq = group q by all;\nq = foreach q generate " +
              ", ".join(f"sum('{k}') as '{k}', {expr} as '{k}_Sub'" for k, expr in subs) + ";")
    month = "(case " + " ".join(f"when 'Key_Date_Month' == \"{i + 1:02d}\" then \"{m}\"" for i, m in enumerate(MONTHS)) + " end)"
    coming = (load + "q = filter q by 'Days_Out' >= 0 && 'Days_Out' <= 180 && 'Stage' in [" +
              ", ".join(f'"{k}"' for k in COMING) + "];\n"
              f"q = foreach q generate 'Key_Date_Year' + \"-\" + 'Key_Date_Month' as 'Ym', {month} + \" '\" + substr('Key_Date_Year', 3, 2) as 'Month', 'Milestone' as 'Milestone';\n"
              "q = group q by ('Ym', 'Month', 'Milestone');\nq = foreach q generate 'Ym', 'Month', 'Milestone', count() as 'Items';\n"
              "q = order q by 'Ym' asc;\nq = foreach q generate 'Month', 'Milestone', 'Items';")
    actions = (load + "q = filter q by 'Alert' != \"\";\n"
               "q = foreach q generate 'Signal' as 'Signal', 'Item' as 'Item', 'Timing' as 'Timing', 'When' as 'Date', "
               "'Owner' as 'Owner', 'Priority' as 'Priority', 'Days_Out' as 'Days_Out';\n"
               "q = order q by ('Priority' asc, 'Days_Out' asc);\nq = limit q 12;\n"
               "q = foreach q generate 'Signal', 'Item', 'Timing', 'Owner';")
    return {"kpi_1": P._saql_step(load + "q = group q by all;\nq = foreach q generate " + ", ".join(kpi) + ";", "Alerts"),
            "stages_1": P._saql_step(stages, "Lifecycle path"), "coming_1": P._saql_step(coming, "Coming up"),
            "actions_1": P._saql_step(actions, "Next actions")}


def dashboard_state():
    import copy, uuid
    from revintel import account360 as P
    ref = json.load(open(P.LAYOUT))
    v = lambda step, f: P._val(step, f)
    bind = lambda step, f: P._bind(step, f)
    W = {"header": P._rich([
        ("left", [("Account Lifecycle", {"size": "20px", "bold": True, "color": "#FFFFFF"}), ("     ", {"size": "14px"}),
                  ("[TotalText]", {"size": "14px", "bold": True, "color": bind("kpi_1", "C_Total")})]),
        ("left", [("Deal, proposal, contract and project for this account, and what needs action first  ·  As of ",
                   {"size": "12px", "color": "#C9D7E8"}), ("[AsOf]", {"size": "12px", "color": "#C9D7E8"})]),
    ], {"TotalText": v("kpi_1", "TotalText"), "AsOf": v("kpi_1", "AsOf")})}
    for f, icon, short, *_ in TILES:
        c = bind("kpi_1", f"C_{f}")
        W[f"tile_{f}"] = P._rich([
            ("left", [(f"{icon}  {short}", {"size": "12px", "color": INK})]),
            ("left", [(f"[{f}]", {"size": "28px", "bold": True, "color": c})]),
            ("left", [(f"[H_{f}]", {"size": "12px", "bold": True, "color": c})]),
        ], {f: v("kpi_1", f), f"H_{f}": v("kpi_1", f"H_{f}")}, menu=True)
    for key, title, _, color in STAGES:
        k = {"1 Opportunity": "O", "2 Quote": "Q", "3 Contract": "C", "4 Project": "P"}[key]
        W[f"stage_{k}"] = P._rich([
            ("left", [(title, {"size": "11px", "bold": True, "color": color})]),
            ("left", [(f"[{k}]", {"size": "26px", "bold": True, "color": INK})]),
            ("left", [(f"[{k}_Sub]", {"size": "12px", "color": MUTED})]),
        ], {k: v("stages_1", k), f"{k}_Sub": v("stages_1", f"{k}_Sub")})
    for i in range(3):
        W[f"arrow_{i}"] = P._rich([("center", [("›", {"size": "24px", "color": QUIET})])])
    label = lambda t: P._rich([("left", [(t, {"size": "11px", "bold": True, "color": MUTED})])])
    W["label_path"], W["label_coming"], W["label_actions"] = (label("THE LIFECYCLE"), label("COMING UP  ·  NEXT 6 MONTHS"),
                                                              label("NEXT ACTIONS  ·  MOST URGENT FIRST"))
    chart = copy.deepcopy(ref["widgets"]["chart_3"]); cp = chart["parameters"]
    cp.update(step="coming_1", visualizationType="stackvbar", showMeasureTitle=False, showValues=True,
              columnMap={"dimensionAxis": ["Month"], "plots": ["Items"], "split": ["Milestone"], "trellis": []},
              legend={**cp["legend"], "show": True, "showHeader": False, "position": "top-left"})
    cp["tooltip"] = {"content": {"legend": {"showBinLabel": True, "measures": ["Items"], "showNullValues": True, "customizeLegend": True,
                                            "showPercentage": False, "showDimensions": True, "showMeasures": True, "dimensions": ["Month", "Milestone"]}}}
    cp["title"] = {**cp.get("title", {}), "label": ""}
    cp["measureAxis1"] = {**cp.get("measureAxis1", {}), "title": "", "showTitle": False}
    cp.pop("measureAxis2", None)
    cp["dimensionAxis"] = {**cp.get("dimensionAxis", {}), "showTitle": False}
    W["coming"] = chart
    table = copy.deepcopy(ref["widgets"]["table_1"]); tp = table["parameters"]
    tp.update(step="actions_1", totals=False, columnProperties={})
    for k in ("headerProperties", "evenRowColor", "oddRowColor"):
        tp.pop(k, None)
    W["actions"] = table

    card = lambda bg="#FFFFFF", edge=None, color="#E6ECF2": {"backgroundColor": bg, "borderColor": color, "borderEdges": edge or [],
                                                             "borderRadius": 12, "borderWidth": 3 if edge else 1}
    clear = {"backgroundColor": "rgba(255, 255, 255, 0)", "borderColor": "#E6ECF2", "borderEdges": [], "borderRadius": 0, "borderWidth": 0}
    pos = [("header", 0, 0, 4, 48, dict(card(NAVY), borderRadius=12, borderColor=NAVY))]
    widths = [10, 9, 10, 9, 10]
    for i, (f, *_rest) in enumerate(TILES):
        pos.append((f"tile_{f}", 5, sum(widths[:i]), 6, widths[i], dict(card(), backgroundColor=bind("kpi_1", f"B_{f}"))))
    pos.append(("label_path", 12, 0, 2, 48, clear))   # 2 rows: at 1 the 11px label is cut off
    col = 0
    for i, (key, _, color, _) in enumerate(STAGES):
        k = {"1 Opportunity": "O", "2 Quote": "Q", "3 Contract": "C", "4 Project": "P"}[key]
        w = 11 if i < 3 else 12
        pos.append((f"stage_{k}", 14, col, 5, w, card(edge=["top"], color=color)))
        col += w
        if i < 3:
            pos.append((f"arrow_{i}", 14, col, 5, 1, clear))
            col += 1
    pos += [("label_coming", 20, 0, 2, 18, clear), ("label_actions", 20, 18, 2, 30, clear),
            ("coming", 22, 0, 16, 18, card()), ("actions", 22, 18, 16, 30, card())]
    layout = {"name": "Default", "numColumns": 48, "rowHeight": "fine",
              "style": {"alignmentX": "left", "alignmentY": "top", "backgroundColor": PAGE, "cellSpacingX": 8, "cellSpacingY": 8,
                        "fit": "fitwidth", "gutterColor": PAGE},
              "pages": [{"label": "Lifecycle", "name": str(uuid.uuid5(uuid.NAMESPACE_URL, DATASET)), "navigationHidden": False,
                         "widgets": [{"name": n, "row": r, "column": c, "rowspan": rs, "colspan": cs, "widgetStyle": st}
                                     for n, r, c, rs, cs, st in pos]}]}
    return {"steps": _steps(), "widgets": W, "filters": [], "parameters": [], "layouts": [],
            "dataSourceLinksInfo": {"enableAutomaticLinking": False, "excludeRelationships": [], "links": []},
            "widgetStyle": ref["widgetStyle"], "gridLayouts": [layout]}


def set_colors():
    """A chart's series colours can't be set on the widget: it takes the palette in the order the series appear, so
    an account with only deals got the contracts' colour. Member colours in the dataset's user XMD fix each
    Milestone to its stage card's colour. An upload makes a new version, so this runs after every upload."""
    d = A.rest(f"/services/data/v62.0/wave/datasets/{DATASET}")
    url = f"/services/data/v62.0/wave/datasets/{d['id']}/versions/{d['currentVersionId']}/xmds/user"
    color = {s: c for s, _, c, _ in STAGES}
    xmd = {"dimensions": [{"field": "Milestone", "members": [{"member": m, "color": color[s]} for s, m in COMING.items()]}]}
    r = A.rest(url, "PUT", xmd)
    if not isinstance(r, dict) or not r.get("dimensions"):
        raise SystemExit(f"The Milestone colours weren't saved: {json.dumps(r)[:600]}")


def check_steps(state):
    """Runs every step's SAQL against the uploaded dataset, so a bad query stops the build before the dashboard is
    saved (a dashboard saves fine with a broken step and shows the error only when opened)."""
    d = A.rest(f"/services/data/v62.0/wave/datasets/{DATASET}")
    for name, step in state["steps"].items():
        saql = step["query"].replace(f'load "{DATASET}"', f'load "{d["id"]}/{d["currentVersionId"]}"')
        r = A.rest("/services/data/v62.0/wave/query", "POST", {"query": saql})
        if not isinstance(r, dict) or "results" not in r:
            raise SystemExit(f"Step {name} failed: {json.dumps(r)[:600]}\n{step['query']}")
        print(f"  step {name}: {len(r['results']['records'])} rows")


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
    set_colors()
    state = dashboard_state()
    check_steps(state)
    cp = A.load_cp()
    body = {"label": DASH_LABEL, "state": state, "folder": {"id": app_id},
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
