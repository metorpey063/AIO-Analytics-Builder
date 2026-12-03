"""The Opportunity fields an Einstein Discovery win-likelihood model needs, beyond the ones the org already has.

    python3 -m revintel <demo> ed-fields            # dry run: what exists, what would be created
    python3 -m revintel <demo> ed-fields --apply    # create the fields, give access, add the competitor values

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

and four values added to the existing Competitor picklist: Dopple Ganger Inc., PoleVision Analytics, GridSight Systems,
Keystone Asset Software (the existing Competitor A/B/C stay). A new field gets no field-level security for anyone, so
read/edit goes through the AIO_Demo_Field_Access permission set (the one the External ID field uses), assigned to the user
running this and to the walkthrough's rep and leader so they can see the values. Writing values onto the open deals is a
separate step. Idempotent: what exists is left alone.
"""

import json

from revintel.config import C, OUT, opt
from revintel import apply as A

OBJECT = "Opportunity"
PERMSET = "AIO_Demo_Field_Access"
API = "/services/data/v62.0"
COMPETITORS = ["Dopple Ganger Inc.", "PoleVision Analytics", "GridSight Systems", "Keystone Asset Software"]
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


def run(apply=False):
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
