"""
Snapshot: the service story loaded into the source org (seed.py), read back from its DMOs as the package data.

Maintainer-only and read-only on the org. For each data-contract table it reads the DMO columns the dashboards
use, keeping this demo's rows: its cases (Case.Demo_Case_ID__c = svc-{slug}-...), the service rows its custom
objects synced (ssot__DataSourceObjectId__c = AIO_Svc_*__c), and only the users, queues/roles, business hours
and presence statuses those rows point at. So the CSV-backed deploy shows exactly the numbers the real org's
Service Insights shows.

    python3 -m serviceinsights snapshot demos/osmose_service

Writes serviceinsights/package/data/{table}.csv.gz and snapshot.json (capture date, presenter, row counts).
Case subjects and descriptions are rewritten from generic templates (seeded by the case id) so the package
carries no customer's product names. deploy.py shifts every date by (deploy day - capture day) and gives the
presenter's rows to whoever deploys, so My Service Performance shows their own numbers.
"""

import csv
import gzip
import json
import os
import random
from datetime import date

from serviceinsights import generate as G, objects as O
from serviceinsights.capture import PKG_DIR
from serviceinsights.seed import Seed

DATA_DIR = os.path.join(PKG_DIR, "data")
PAGE = 4000


def _rows(s, dmo, cols, where):
    sel = ", ".join(f'"{c}"' for c in cols)
    out, off = [], 0
    while True:
        page = s.sql(f'SELECT {sel} FROM "{dmo}" WHERE {where} ORDER BY "ssot__Id__c" LIMIT {PAGE} OFFSET {off}')
        out += page
        if len(page) < PAGE:
            return out
        off += PAGE


def _in(col, ids):
    ids = sorted(i for i in ids if i)
    return f'"{col}" IN (' + ",".join(f"'{i}'" for i in ids) + ")" if ids else "1 = 0"


def _generic_text(rows):
    """Subject + Description from the generic templates, stable per case."""
    subj, prods = G.DEFAULTS["subjects"], G.DEFAULTS["products"]
    for r in rows:
        rng = random.Random(r["Record_Id"])
        t = r.get("CaseTypeId") or "General"
        text = rng.choice(subj.get(t, subj["General"])).format(product=rng.choice(prods))
        text = text[0].upper() + text[1:]
        r["Subject"] = text
        r["Description"] = f"{text}. Reported through {(r.get('CaseCreationChannelId') or 'the web').lower()}."


def snapshot(demo_dir):
    s = Seed(demo_dir)
    contract = json.load(open(os.path.join(PKG_DIR, "data_contract.json")))
    facts = s.facts()
    case_ids = list(s._case_ids().values())
    if not case_ids:
        raise SystemExit(f"No cases for {s.slug} in {s.alias}; run `seed {demo_dir} apply` first")
    src = {spec["dmo"]: obj for obj, spec in O.OBJECTS.items()}   # DMO -> our custom object
    data = {}

    def read(table, where):
        spec = contract[table]
        cols = [f["dmoField"] for f in spec["fields"]]
        rows = _rows(s, spec["dmo"], cols, where)
        data[table] = [{f["name"]: v for f, v in zip(spec["fields"], r)} for r in rows]
        print(f"  {table:24} {len(data[table]):6}")

    # facts first: cases (IN-lists in chunks), then everything our custom objects synced
    spec = contract["Case"]
    data["Case"] = []
    for i in range(0, len(case_ids), 800):
        rows = _rows(s, spec["dmo"], [f["dmoField"] for f in spec["fields"]], _in("ssot__Id__c", case_ids[i:i + 800]))
        data["Case"] += [{f["name"]: v for f, v in zip(spec["fields"], r)} for r in rows]
    print(f"  {'Case':24} {len(data['Case']):6}")
    for table, spec in contract.items():
        obj = src.get(spec["dmo"])
        if obj:
            read(table, f"\"ssot__DataSourceObjectId__c\" = '{O.api(obj)}'")

    # dimension rows: only what the facts point at
    users = {facts["agents"][a]["id"] for a in facts["agents"]}
    users |= {r["UserId"] for t in ("AgentWork", "AgentServicePresence") for r in data[t]}
    users |= {r["AssignedUserId"] for r in data["Case"] if str(r["AssignedUserId"]).startswith("005")}
    read("User", _in("ssot__Id__c", users))
    groups = {r["UserGroupId"] for r in data["AgentWork"]} | {r["UserGroupId"] for r in data["User"]}
    groups |= {r["AssignedUserId"] for r in data["Case"] if str(r["AssignedUserId"]).startswith("00G")}
    read("UserGroup", _in("ssot__Id__c", groups))
    read("OperatingHours", _in("ssot__Id__c", {r["CaseSupportWorkHoursId"] for r in data["Case"]}))
    read("ServicePresenceStatus", _in("ssot__Id__c", {r["ServicePresenceStatusId"] for r in data["AgentServicePresence"]}))

    missing = set(contract) - set(data)
    if missing:
        raise SystemExit(f"snapshot: no rows read for {sorted(missing)}")
    _generic_text(data["Case"])

    os.makedirs(DATA_DIR, exist_ok=True)
    for table, rows in data.items():
        cols = [f["name"] for f in contract[table]["fields"]]
        with gzip.open(os.path.join(DATA_DIR, f"{table}.csv.gz"), "wt", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows({k: ("" if v is None else v) for k, v in r.items()} for r in rows)
    presenter = facts["agents"][facts["presenter"]]["id"]
    meta = {"capture_date": str(date.today()), "source": s.alias, "demo": s.slug, "presenter_user_id": presenter,
            "rows": {t: len(r) for t, r in data.items()}}
    json.dump(meta, open(os.path.join(DATA_DIR, "snapshot.json"), "w"), indent=1)
    size = sum(os.path.getsize(os.path.join(DATA_DIR, f)) for f in os.listdir(DATA_DIR))
    print(f"wrote {DATA_DIR} ({size / 1e6:.1f} MB), presenter {facts['presenter']} -> the deploying user")
    return meta
