"""A Business Unit on every demo opportunity, from its products: the customer's own reporting dimension.

    python3 -m revintel <demo> business-unit            # dry run: the field, and deals per business unit
    python3 -m revintel <demo> business-unit --apply    # create Opportunity.Business_Unit__c and set it on the deals

Config: BUSINESS_UNITS = {"units": ["Wood", "Steel", ...], "products": {"<PRODUCTS key>": "<unit>", ...}}.
A deal's unit is its largest line item's (by TotalPrice). The field is a picklist of every unit, with read/edit
through the AIO_Demo_Field_Access permission set (the running user, the featured rep and the sales leader), like the
Einstein Discovery fields. Re-run after `add` (new deals) or a `roll` that changes products; the agent model and the
lifecycle dataset read the field.
"""

import json
from collections import Counter, defaultdict

from revintel import apply as A
from revintel import ed_fields as F
from revintel.config import C, opt

FIELD = "Business_Unit__c"
LABEL = "Business Unit"


def _settings():
    s = opt("BUSINESS_UNITS", None)
    if not s:
        raise SystemExit("Set BUSINESS_UNITS = {\"units\": [...], \"products\": {product key: unit}} in the demo config.")
    by_name = {}
    for key, unit in s["products"].items():
        p = C.PRODUCTS.get(key)
        if not p:
            raise SystemExit(f"BUSINESS_UNITS names product {key}, which isn't in PRODUCTS.")
        by_name[p.get("name") or p["label"]] = unit
    return s["units"], by_name


def plan():
    units, by_name = _settings()
    best = defaultdict(lambda: (-1, None))
    for li in A.query("SELECT OpportunityId, TotalPrice, Product2.Name FROM OpportunityLineItem WHERE "
                      f"Opportunity.Demo_External_ID__c LIKE '{C.EXT_PREFIX}-%'"):
        unit = by_name.get((li.get("Product2") or {}).get("Name"))
        if unit and (li.get("TotalPrice") or 0) > best[li["OpportunityId"]][0]:
            best[li["OpportunityId"]] = (li.get("TotalPrice") or 0, unit)
    return units, {oid: unit for oid, (_, unit) in best.items()}


def run(apply=False):
    units, want = plan()
    have = F._field_id(FIELD)
    current = {o["Id"]: o.get(FIELD) for o in A.query(
        f"SELECT Id{', ' + FIELD if have else ''} FROM Opportunity WHERE Demo_External_ID__c LIKE '{C.EXT_PREFIX}-%'")}
    print(f"Opportunity.{FIELD} {'(exists)' if have else '(new)'} on {C.ORG_ALIAS}: {', '.join(units)}")
    print(f"  {len(want)} of {len(current)} demo deals have a product with a business unit:")
    for unit, n in Counter(want.values()).most_common():
        print(f"    {unit:<14} {n}")
    changes = [{"Id": oid, FIELD: unit} for oid, unit in want.items() if current.get(oid) != unit]
    if not apply:
        print(f"Dry run: {len(changes)} deals would change. Add --apply.")
        return
    if not have:
        r = A.rest(f"{F.API}/tooling/sobjects/CustomField", "POST", {"FullName": f"Opportunity.{FIELD}", "Metadata": {
            "label": LABEL, **F._picklist(units),
            "description": "The business unit the deal's largest product belongs to. Written by AIO from the line items."}})
        if not isinstance(r, dict) or not r.get("id"):
            raise SystemExit(f"Couldn't create {FIELD}: {json.dumps(r)[:500]}")
        print(f"  created {FIELD}")
    ps = F._permset()
    full = f"Opportunity.{FIELD}"
    if not A.query(f"SELECT Id FROM FieldPermissions WHERE ParentId = '{ps}' AND Field = '{full}'"):
        r = A.rest(f"{F.API}/sobjects/FieldPermissions", "POST", {"ParentId": ps, "SobjectType": "Opportunity", "Field": full,
                                                                  "PermissionsRead": True, "PermissionsEdit": True})
        if not isinstance(r, dict) or not r.get("id"):
            raise SystemExit(f"Couldn't grant access to {FIELD}: {json.dumps(r)[:300]}")
    for uid in F._users():
        if not A.query(f"SELECT Id FROM PermissionSetAssignment WHERE PermissionSetId = '{ps}' AND AssigneeId = '{uid}'"):
            A.rest(f"{F.API}/sobjects/PermissionSetAssignment", "POST", {"PermissionSetId": ps, "AssigneeId": uid})
    if changes:
        A.bulk("update", "Opportunity", changes, cols=["Id", FIELD])
    print(f"  {len(changes)} deals updated; access through {F.PERMSET}.")
