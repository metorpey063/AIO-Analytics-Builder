"""The Opportunity fields an Einstein Discovery win-likelihood model needs, beyond the ones the org already has.

    python3 -m revintel <demo> ed-fields            # dry run: what exists, what would be created
    python3 -m revintel <demo> ed-fields --apply    # create the fields, give access, add the competitor values
    python3 -m revintel <demo> ed-fields --values --apply         # fill the model's inputs on the open deals
    python3 -m revintel <demo> ed-fields --refresh-counts --apply # recalculate the two counts that go stale

The model (see `ed-dataset`) learns from these columns, and a deployed model scores each open deal from the same fields on
the Opportunity record, so they have to exist there. Already in the org and reused: Exec_Meeting__c, Interactive_Demo__c,
SDO_Sales_Discount__c, SDO_Sales_Project_Budgeted__c, SDO_Sales_Complete_ROI_Analysis__c, SDO_Sales_Contract_Terms__c,
SDO_Sales_Competitor__c, PushCount. Created here (Tooling API, like the External ID field):

  Compete_Team_Engaged__c      checkbox     the deal compete team is working the deal
  Quote_Status__c              picklist     None / Draft / Presented / Accepted / Expired
  Decision_Maker_Met__c        checkbox     a meeting with the decision maker is logged
  Timeline_Confirmed__c        checkbox     the customer has confirmed the timeline
  Account_Wins_Past_Year__c    number       closed-won deals on the account in the last 365 days (AIO writes it: a roll-up
                                            can't sit on the Opportunity, the parent of nothing it counts)
  Activities_Last_30_Days__c   number       tasks and events in the last 30 days (AIO writes it)
  Days_Since_Last_Activity__c  formula      TODAY() - LastActivityDate

and five values added to the existing Competitor picklist: Dopple Ganger Inc., PoleVision Analytics, GridSight Systems,
Keystone Asset Software and None (the existing Competitor A/B/C stay). A new field gets no field-level security for anyone, so
read/edit goes through the AIO_Demo_Field_Access permission set (the one the External ID field uses), assigned to the user
running this and to the walkthrough's rep and leader so they can see the values. Writing values onto the open deals is a
separate step: `ed-fields --values [--apply]` (below). Idempotent: what exists is left alone.

Two of the fields are counts AIO writes (Activities_Last_30_Days__c, Account_Wins_Past_Year__c): a formula can't count related
records, so they go stale as the days pass. Days_Since_Last_Activity__c is a formula and ages by itself. `--refresh-counts`
recalculates the two counts from the org's real tasks, events and closed deals, for the open demo deals; `roll --apply` runs it
(when the fields exist), and the Web UI has a button, so run one before a demo.

`--values` fills the model's inputs on the org's open demo opportunities, from the same generator as the training data
(story-consistent: the featured renewal gets Dopple Ganger, compete team not engaged, an expired quote, no decision-maker
meeting, an unconfirmed timeline; account wins and the rest come from the org). A deployed model reads these from each
record, and lists any that are blank under "Data Alerts". The existing SDO fields it reads (Competitor, Contract Terms,
Discount %, Lead Source, Exec Meeting, Interactive Demo, Project Budgeted, ROI Analysis) are written too. Only the open
opportunities with a Demo_External_ID__c; nothing else in the org.
"""

import json

from revintel.config import C, OUT, opt
from revintel import apply as A

OBJECT = "Opportunity"
PERMSET = "AIO_Demo_Field_Access"
API = "/services/data/v62.0"
COMPETITORS = ["Dopple Ganger Inc.", "PoleVision Analytics", "GridSight Systems", "Keystone Asset Software", "None"]   # "None": the training data has it as a value, so a deal with no competitor is not "missing"
QUOTE_STATUS = ["None", "Draft", "Presented", "Accepted", "Expired"]


def _picklist(values, default=None):
    return {"type": "Picklist", "valueSet": {"valueSetDefinition": {"sorted": False, "value": [
        {"fullName": v, "label": v, "default": v == default} for v in values]}}}


FIELDS = [
    ("Compete_Team_Engaged__c", "Compete Team Engaged", {"type": "Checkbox", "defaultValue": "false"},
     "The deal compete team is engaged on this opportunity. An Einstein Discovery win-likelihood predictor."),
    ("Quote_Status__c", "Quote Status", _picklist(QUOTE_STATUS, "None"),
     "Status of the customer's current quote. An Einstein Discovery win-likelihood predictor."),
    ("Decision_Maker_Met__c", "Decision Maker Met", {"type": "Checkbox", "defaultValue": "false"},
     "A meeting with the decision maker has taken place. An Einstein Discovery win-likelihood predictor."),
    ("Timeline_Confirmed__c", "Timeline Confirmed", {"type": "Checkbox", "defaultValue": "false"},
     "The customer has confirmed the timeline. An Einstein Discovery win-likelihood predictor."),
    ("Account_Wins_Past_Year__c", "Account Wins Past Year", {"type": "Number", "precision": 3, "scale": 0},
     "Closed-won opportunities on the account in the last 365 days. Written by AIO. An Einstein Discovery predictor."),
    ("Activities_Last_30_Days__c", "Activities Last 30 Days", {"type": "Number", "precision": 4, "scale": 0},
     "Tasks and events on the opportunity in the last 30 days. Written by AIO. An Einstein Discovery predictor."),
    ("Days_Since_Last_Activity__c", "Days Since Last Activity",
     {"type": "Number", "precision": 18, "scale": 0, "formula": "IF(ISBLANK(LastActivityDate), null, TODAY() - LastActivityDate)",
      "formulaTreatBlanksAs": "BlankAsBlank"},
     "Days since the opportunity's last activity. An Einstein Discovery predictor."),
]


def _no_nulls(x):
    if isinstance(x, dict):
        return {k: _no_nulls(v) for k, v in x.items() if v is not None}
    if isinstance(x, list):
        return [_no_nulls(i) for i in x]
    return x


def _tooling(soql):
    return A.sf("data", "query", "--use-tooling-api", "-q", soql)["records"]


def _field_id(api):
    rows = _tooling(f"SELECT Id FROM CustomField WHERE DeveloperName = '{api[:-3]}' AND TableEnumOrId = '{OBJECT}'")
    return rows[0]["Id"] if rows else None


def _permset():
    rows = A.query(f"SELECT Id FROM PermissionSet WHERE Name = '{PERMSET}'")
    if rows:
        return rows[0]["Id"]
    r = A.rest(f"{API}/sobjects/PermissionSet", "POST", {"Name": PERMSET, "Label": "AIO Demo Field Access",
                                                         "Description": "Read/edit on fields AIO Analytics Builder creates for demos"})
    if not isinstance(r, dict) or not r.get("id"):
        raise SystemExit(f"Couldn't create the {PERMSET} permission set: {json.dumps(r)[:300]}")
    return r["id"]


def _users():
    """The running user, and the walkthrough's rep and leader (they need to see the values)."""
    me = A.sf("org", "display")["username"]
    ids = [r["Id"] for r in A.query(f"SELECT Id FROM User WHERE Username = '{me}'")]
    feat = {}
    try:
        feat = json.load(open(f"{OUT}/featured.json"))
    except (OSError, ValueError):
        pass
    for key in (feat.get("lead"), opt("SALES_LEADER", None)):
        uid = C.USERS.get(key) if key else None
        if uid and uid not in ids:
            ids.append(uid)
    return ids


VALUE_FIELDS = {"Competitor": "SDO_Sales_Competitor__c", "Compete Team Engaged": "Compete_Team_Engaged__c",
                "Quote Status": "Quote_Status__c", "Decision Maker Met": "Decision_Maker_Met__c",
                "Executive Meeting": "Exec_Meeting__c", "Interactive Demo": "Interactive_Demo__c",
                "Timeline Confirmed": "Timeline_Confirmed__c", "Project Budgeted": "SDO_Sales_Project_Budgeted__c",
                "ROI Analysis Complete": "SDO_Sales_Complete_ROI_Analysis__c", "Contract Terms": "SDO_Sales_Contract_Terms__c",
                "Discount Percent": "SDO_Sales_Discount__c", "Account Wins Past Year": "Account_Wins_Past_Year__c",
                "Activities Last 30 Days": "Activities_Last_30_Days__c", "Lead Source": "LeadSource"}


def live_counts(opp_ids):
    """Tasks and events on each opportunity in the last 30 days (what Activities_Last_30_Days__c holds)."""
    counts = {}
    ids = ",".join(f"'{i}'" for i in opp_ids)
    for obj in ("Task", "Event"):
        for r in A.query(f"SELECT WhatId, COUNT(Id) n FROM {obj} WHERE WhatId IN ({ids}) AND ActivityDate >= LAST_N_DAYS:30 "
                         "AND ActivityDate <= TODAY GROUP BY WhatId"):
            counts[r["WhatId"]] = counts.get(r["WhatId"], 0) + int(r["n"])
    return counts


def write_values(apply=False):
    """Fill the model's inputs on the open demo deals (see the module docstring)."""
    from revintel import ed_dataset
    rows = ed_dataset.generate_to_score()
    live = live_counts([r["Opportunity ID"] for r in rows])
    for r in rows:   # the two counts come from the org's real activity, not the generator: they change as the days pass
        r["Activities Last 30 Days"] = live.get(r["Opportunity ID"], 0)
    updates = [{"Id": r["Opportunity ID"], **{api: r[col] for col, api in VALUE_FIELDS.items() if r.get(col) not in (None, "")}}
               for r in rows]
    hero = next((r for r in rows if r["Competitor"] == "Dopple Ganger Inc." and r["Compete Team Engaged"] == "false"
                 and r["Quote Status"] == "Expired"), None)
    print(f"Values for {len(updates)} open deals on {C.ORG_ALIAS} {'' if apply else '[DRY RUN, nothing is written]'}")
    if hero:
        print(f"  the featured deal: {hero['Opportunity Name']}: "
              + ", ".join(f"{k} {hero[k]}" for k in ("Competitor", "Compete Team Engaged", "Quote Status", "Decision Maker Met",
                                                       "Timeline Confirmed", "Account Wins Past Year")))
    if not apply:
        print("Dry run. Add --apply to write them.")
        return
    A.bulk("update", OBJECT, updates, cols=["Id"] + list(VALUE_FIELDS.values()))
    print("Written. Reload an opportunity page: the prediction's Data Alerts should shrink to what the record genuinely lacks.")


def refresh_counts(apply=False, quiet=False):
    """Recalculate Activities_Last_30_Days__c and Account_Wins_Past_Year__c on the open demo deals from the org's real data."""
    say = (lambda *a: None) if quiet else print
    if not _field_id("Activities_Last_30_Days__c") or not _field_id("Account_Wins_Past_Year__c"):
        say("The model's Opportunity fields aren't there yet (ed-fields --apply creates them): nothing to refresh.")
        return 0
    opps = A.query("SELECT Id, AccountId, Account_Wins_Past_Year__c, Activities_Last_30_Days__c FROM Opportunity "
                   "WHERE IsClosed = false AND Demo_External_ID__c != null")
    if not opps:
        return 0
    acts = live_counts([o["Id"] for o in opps])
    wins = {r["AccountId"]: int(r["n"]) for r in A.query(
        "SELECT AccountId, COUNT(Id) n FROM Opportunity WHERE IsWon = true AND CloseDate = LAST_N_DAYS:365 GROUP BY AccountId")}
    changes = []
    for o in opps:
        a, w = acts.get(o["Id"], 0), wins.get(o["AccountId"], 0)
        if int(o.get("Activities_Last_30_Days__c") or 0) != a or int(o.get("Account_Wins_Past_Year__c") or 0) != w:
            changes.append({"Id": o["Id"], "Activities_Last_30_Days__c": a, "Account_Wins_Past_Year__c": w})
    say(f"Model input counts: {len(changes)} of {len(opps)} open deals changed {'' if apply else '[DRY RUN, nothing is written]'}")
    if changes and apply:
        A.bulk("update", OBJECT, changes, cols=["Id", "Activities_Last_30_Days__c", "Account_Wins_Past_Year__c"])
    return len(changes)


def run(apply=False, values=False, counts=False):
    if counts:
        return refresh_counts(apply)
    if values:
        return write_values(apply)
    have = {api: _field_id(api) for api, *_ in FIELDS}
    todo = [f for f in FIELDS if not have[f[0]]]
    comp_id = _tooling("SELECT Id FROM CustomField WHERE DeveloperName = 'SDO_Sales_Competitor' "
                       f"AND TableEnumOrId = '{OBJECT}'")
    comp = A.rest(f"{API}/tooling/sobjects/CustomField/{comp_id[0]['Id']}") if comp_id else None
    existing_vals = {v["valueName"] if "valueName" in v else v.get("fullName") for v in
                     (comp["Metadata"]["valueSet"]["valueSetDefinition"]["value"] if comp else [])}
    new_vals = [v for v in COMPETITORS if v not in existing_vals]
    print(f"Opportunity fields {'' if apply else '[DRY RUN, nothing is written] '}on {C.ORG_ALIAS}:")
    for api, label, _, _ in FIELDS:
        print(f"  {'=' if have[api] else '+'} {api:<30} {label}{'  (exists)' if have[api] else ''}")
    print(f"  {'+' if new_vals else '='} SDO_Sales_Competitor__c values: {', '.join(new_vals) if new_vals else 'all four already there'}")
    if not apply:
        print("Dry run. Add --apply to create them.")
        return
    created = []
    for api, label, spec, desc in todo:
        r = A.rest(f"{API}/tooling/sobjects/CustomField", "POST",
                   {"FullName": f"{OBJECT}.{api}", "Metadata": {"label": label, "description": desc, **spec}})
        if not isinstance(r, dict) or not r.get("id"):
            raise SystemExit(f"Couldn't create {api}: {json.dumps(r)[:500]}")
        created.append(api)
        print(f"  created {api}")
    if new_vals:
        md = _no_nulls(comp["Metadata"])   # the GET returns nulls the API won't take back
        md["valueSet"]["valueSetDefinition"]["value"] += [{"valueName": v, "label": v, "default": False} for v in new_vals]
        r = A.rest(f"{API}/tooling/sobjects/CustomField/{comp_id[0]['Id']}", "PATCH", {"Metadata": md})
        if isinstance(r, list) and r and r[0].get("errorCode"):   # a PATCH answers 204 with nothing when it works
            print(f"  ! couldn't add the competitor values: {json.dumps(r)[:400]}", flush=True)
        else:
            print(f"  added {len(new_vals)} values to SDO_Sales_Competitor__c")
    # access: new fields have no field-level security for anyone
    ps = _permset()
    for api, *_ in FIELDS:
        full = f"{OBJECT}.{api}"
        if not A.query(f"SELECT Id FROM FieldPermissions WHERE ParentId = '{ps}' AND Field = '{full}'"):
            formula = api == "Days_Since_Last_Activity__c"
            r = A.rest(f"{API}/sobjects/FieldPermissions", "POST", {"ParentId": ps, "SobjectType": OBJECT, "Field": full,
                                                                    "PermissionsRead": True, "PermissionsEdit": not formula})
            if not isinstance(r, dict) or not r.get("id"):
                print(f"  ! couldn't grant access to {api}: {json.dumps(r)[:200]}")
    for uid in _users():
        if not A.query(f"SELECT Id FROM PermissionSetAssignment WHERE PermissionSetId = '{ps}' AND AssigneeId = '{uid}'"):
            A.rest(f"{API}/sobjects/PermissionSetAssignment", "POST", {"PermissionSetId": ps, "AssigneeId": uid})
    print(f"Access granted through the {PERMSET} permission set. "
          + ("Next: write values onto the open deals, then deploy the model." if created else "Nothing new to create."))
