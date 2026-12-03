"""
Deploy Service Insights (Cases, Omni-Channel, My Service Performance) to any org with Data Cloud, backed by the
package's snapshot data instead of live CRM streams. The phases are Sales Insights' (salesinsights/deploy.py):
preflight -> data -> sdm -> semantic -> vizzes -> dashboards -> verify, checkpointed in
demos/service_insights/{profile}/checkpoint.json; reset deletes only what the checkpoint lists.

    python3 -m serviceinsights check  --profile <key>    # read-only preflight
    python3 -m serviceinsights deploy --profile <key>    # resumes where it stopped
    python3 -m serviceinsights status --profile <key>
    python3 -m serviceinsights reset  --profile <key>

The data comes from package/data (snapshot.py), adjusted at deploy time:
  - every date moves forward by the whole weeks since the capture, so "last 30 days" stays full and weekdays stay weekdays
  - the presenter's rows become the deploying user's (id, name, username): My Service Performance filters on the
    viewer (USERID15()), so whoever deploys sees their own numbers
"""

import csv
import gzip
import json
import os
from datetime import date, datetime, timedelta

from salesinsights import deploy as engine
from serviceinsights.capture import PKG_DIR

DATA_DIR = os.path.join(PKG_DIR, "data")


def _deployer(org):
    r = engine.requests.get(f"{org.inst}/services/oauth2/userinfo", headers=org.h)
    r.raise_for_status()
    u = r.json()
    return u["user_id"], u.get("name") or u.get("preferred_username"), u.get("preferred_username")


def write_data(data_dir, org):
    meta = json.load(open(os.path.join(DATA_DIR, "snapshot.json")))
    contract = json.load(open(os.path.join(PKG_DIR, "data_contract.json")))
    days = (date.today() - date.fromisoformat(meta["capture_date"])).days
    shift = timedelta(days=round(days / 7) * 7)
    old = meta["presenter_user_id"]
    uid, name, username = _deployer(org)
    os.makedirs(data_dir, exist_ok=True)
    paths = {}
    for table, spec in contract.items():
        dt_cols = {f["name"] for f in spec["fields"] if f["dataType"] in ("DateTime", "Date")}
        cols = [f["name"] for f in spec["fields"]]
        with gzip.open(os.path.join(DATA_DIR, f"{table}.csv.gz"), "rt", newline="") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            for c in cols:
                v = r.get(c, "")
                if v == old:
                    r[c] = uid
                elif c in dt_cols and v:
                    r[c] = (datetime.fromisoformat(v) + shift).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            if table == "User" and r["Record_Id"] == uid:
                r["FullName"], r["Username"] = name, username
        paths[table] = os.path.join(data_dir, f"{table}.csv")
        with open(paths[table], "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    print(f"  data from the {meta['capture_date']} snapshot, dates moved {shift.days} days; "
          f"presenter rows -> {name}")
    return paths


SERVICE = engine.Product("service_insights", "Service Insights", "Extended_Service_Insights_SDM_07a",
                         "service_insights_package.json", "Service Insights (standalone), deployed by AIO",
                         write_data, pkg_dir=PKG_DIR,
                         viz_api=("v68.0", "minorVersion=10"))   # captured at 68.10; v67.0 rejects stylesheet autoContrast


def run(cmd, profile):
    getattr(engine, cmd)(profile, SERVICE)
