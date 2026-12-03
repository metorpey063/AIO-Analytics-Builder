"""Support cases for the demo accounts, so Account 360 / Opportunity 360's Support Cases card tells the story.

    python3 -m revintel <demo> cases             # dry run: print how many cases each account would get
    python3 -m revintel <demo> cases --apply     # insert them (insert-only; tagged so a re-run is a no-op)
    python3 -m revintel <demo> cases --reset --apply   # delete the cases this command created, then insert again

Open cases follow the story: the culprit segments carry more of them and a bigger share is Escalated, the counter-trend
segment has few and none escalated, and every account has a little closed history. The featured account (the
walkthrough's hero) is forced to a clear picture: two escalated, one working, one new. Cases are created through the Bulk
API with CreatedDate in the last 90 days (the CRM Analytics Case recipe reads them on the next `refresh`). A re-run finds them as the cases on the demo's accounts
(Account.Demo_External_ID__c != null) that a Service Insights demo didn't add (mine()), since a Case's Description
can't be filtered; TAG marks them for people.
"""

import json
import os
import random
from datetime import date, datetime, timedelta, timezone

from revintel.config import C, OUT
from revintel import apply as A

TAG = "[AIO demo case]"
SUBJECTS = [
    ("Inspection data won't sync from field tablets", "Crews report overnight sync failing; inspection results from the last two routes are missing."),
    ("Loading analysis report times out on export", "Exporting the system-wide loading analysis to PDF fails after several minutes."),
    ("Question about per-pole pricing on the renewal quote", "The customer asked why the unit price per pole changed from last year."),
    ("New crew onboarding: need training sessions", "Three new inspectors started this month and need admin and mobile app training."),
    ("Pole attribute import mapping error", "A CSV of pole attributes rejects 214 rows with a mapping error on the material column."),
    ("Joint-use attachment report shows duplicate poles", "The attachment report lists the same pole twice for two different attachers."),
    ("Make-ready estimate doesn't match field survey", "The estimated make-ready cost is well under what the survey crew reported."),
    ("User can't log in after SSO change", "Several users get an authentication error since the customer moved identity providers."),
]
ESCALATED = [
    ("SLA missed on priority 1 ticket", "The customer's priority 1 ticket passed its response target; their VP of operations has asked for a call."),
    ("Customer asking to review contract before renewal", "Their procurement team has raised the unresolved tickets as a reason to reopen pricing."),
]


def mine():
    """WHERE clause for this command's cases: those on the demo's accounts, minus any a Service Insights demo
    added to the same accounts (serviceinsights tags those with Case.Demo_Case_ID__c; orgs without the field
    have no service demo cases)."""
    base = "Account.Demo_External_ID__c != null"
    has = A.query("SELECT QualifiedApiName FROM FieldDefinition WHERE EntityDefinition.QualifiedApiName = 'Case' "
                  "AND QualifiedApiName = 'Demo_Case_ID__c'")
    return base + " AND Demo_Case_ID__c = null" if has else base


def _dt(days_ago, rng):
    d = datetime.now(timezone.utc) - timedelta(days=days_ago, hours=rng.randint(0, 9))
    return d.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _owner_pick(rng):
    return rng.choice([u for u in C.USERS.values() if u])


def plan(rng_seed=7):
    """Rows for the Case import: [{...}], and a per-account summary."""
    p = json.load(open(os.path.join(OUT, "plan.json")))
    rng = random.Random(rng_seed)
    from revintel import account360
    hero = account360._featured_account()
    rows, summary = [], {}
    for a in p["accounts"]:
        seg = C.SEGMENTS.get(a["_seg"], {})
        mult = seg.get("mult", 1)
        heat = max(mult, 0)
        if hero and a["Name"] == hero:
            open_status = ["Escalated", "Escalated", "Working", "New"]
            closed_n = 2
        else:
            n_open = min(4, int(rng.random() * (0.5 + 1.4 * heat) + (0.6 if mult >= 1.5 else 0.1)))
            p_esc = 0.0 if mult < 0.5 else min(0.45, 0.12 * heat)
            open_status = []
            for _ in range(n_open):
                r = rng.random()
                open_status.append("Escalated" if r < p_esc else rng.choice(["New", "Working", "Working", "Waiting on Customer"]))
            closed_n = rng.randint(1, 3)
        summary[a["Name"]] = (len(open_status), closed_n, open_status.count("Escalated"))
        pool = list(SUBJECTS)
        rng.shuffle(pool)
        for st in open_status:
            subj, desc = rng.choice(ESCALATED) if st == "Escalated" else pool.pop()
            rows.append({"AccountId": a["Id"], "Subject": subj, "Description": f"{TAG} {desc}", "Status": st,
                         "IsEscalated": "true" if st == "Escalated" else "false",   # the Account Inspector counts this checkbox, not Status
                         "Priority": "High" if st == "Escalated" else rng.choice(["Medium", "Medium", "Low", "High"]),
                         "Origin": rng.choice(["Phone", "Email", "Web"]), "CreatedDate": _dt(rng.randint(2, 40), rng)})
        for _ in range(closed_n):
            subj, desc = pool.pop()
            rows.append({"AccountId": a["Id"], "Subject": subj, "Description": f"{TAG} {desc}", "Status": "Closed", "IsEscalated": "false",
                         "Priority": rng.choice(["Medium", "Low"]), "Origin": rng.choice(["Phone", "Email", "Web"]),
                         "CreatedDate": _dt(rng.randint(45, 90), rng)})
    return rows, summary


def sync_escalated(apply=False):
    """Tick IsEscalated on demo cases whose Status is Escalated (the first build left it off, so the Inspector counted 0)."""
    todo = A.query("SELECT Id FROM Case WHERE Account.Demo_External_ID__c != null AND Status = 'Escalated' AND IsEscalated = false")
    print(f"{len(todo)} escalated cases without the IsEscalated checkbox")
    if todo and apply:
        A.bulk("update", "Case", [{"Id": r["Id"], "IsEscalated": "true"} for r in todo], cols=["Id", "IsEscalated"])
        print("Run `refresh` so CRM Analytics picks it up.")
    elif todo:
        print("Dry run: nothing written. Add --apply.")


def run(apply=False, reset=False, escalated=False):
    if escalated:
        return sync_escalated(apply)
    existing = A.query(f"SELECT Id FROM Case WHERE {mine()}")   # Description can't be filtered
    if existing and not reset:
        print(f"{len(existing)} demo cases already exist; nothing to do (use --reset --apply to rebuild).")
        return
    rows, summary = plan()
    open_n = sum(1 for r in rows if r["Status"] != "Closed")
    print(f"{len(rows)} cases for {len(summary)} accounts ({open_n} open, {sum(v[2] for v in summary.values())} escalated)")
    for name, (o, c, e) in sorted(summary.items(), key=lambda kv: -kv[1][2])[:8]:
        print(f"  {name:48} open {o}  escalated {e}  closed {c}")
    if not apply:
        print("\nDry run: nothing written. Add --apply to insert.")
        return
    if existing:
        A.bulk("delete", "Case", [{"Id": r["Id"]} for r in existing], cols=["Id"])
    A.bulk("import", "Case", rows)
    print("Run `refresh` so CRM Analytics picks the cases up.")
