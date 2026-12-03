"""
Capture: Service Insights Package & Deploy exports -> one portable package + data contract.

Maintainer-only. Reads the three dashboard packages exported from the Tableau Next & Slack org
(each holds that dashboard's vizzes plus the full Extended Service Insights SDM), keeps only the
part of the SDM the dashboards need, and rewrites its data objects from DMOs to placeholder DLOs.
Run again whenever Service Insights changes.

    python3 transfer_assets.py package --source tableau_next_slack \
        --dashboards Cases,Omni_Channel,MyPerformance --slug service_insights_packages
    python3 -m serviceinsights mappings --alias tab-next-and-slack-org-yvh6i7 --out demos/service_insights_packages
    python3 -m serviceinsights capture --from demos/service_insights_packages

Writes serviceinsights/package/service_insights_package.json and data_contract.json.

Differs from salesinsights/capture.py in one way: tables are keyed by the DMO, not by the semantic
object. Service Insights' logical views are HardJoin views over the same DMOs as its data objects
(Case_Contact_Reason_LV reads ssot__Case__dlm, like Case), so every object on one DMO shares one
DLO, and each column is named after its DMO field (ssot__CaseClosureReason__c -> CaseClosureReason).
The contract therefore lists the CRM fields a real org must fill, which is the Part 1 checklist:
`mappings` saves the org's CRM -> DMO field mappings, and capture adds each column's CRM object and field.
"""

import html
import json
import os
import subprocess

from salesinsights.capture import (_Model, _Need, _trace_dashboard, _connect, _calc_order, _clean,
                                   QREF, TYPE_MAP, DMO_ONLY)

DASHBOARDS = ["Cases", "Omni_Channel", "MyPerformance"]
HUB = "Case"  # every object must join to this one (Agent Work and presence reach it through User)
PKG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "package")
SCHEMA_PREFIX = "svc_"

# Deliberate fixes to source calcs, applied at capture. Keep this list short: everything else is verbatim.
SOURCE_FIXES = {}


def _column(dmo_field):
    """ssot__CaseClosureReason__c -> CaseClosureReason; the DMO's Id is the stream's primary key."""
    if dmo_field == "ssot__Id__c":
        return "Record_Id"
    c = dmo_field[len("ssot__"):] if dmo_field.startswith("ssot__") else dmo_field
    c = c[:-3] if c.endswith("__c") else c
    return "X" + c if c[0].isdigit() else c   # Data Cloud prefixes digit-leading names with X


def _dmo_table(dmo):
    """ssot__AgentWork__dlm -> AgentWork"""
    t = dmo[len("ssot__"):] if dmo.startswith("ssot__") else dmo
    return t[:-len("__dlm")] if t.endswith("__dlm") else t


def fetch_mappings(alias, out_dir, dmos):
    """Read-only: the CRM -> DMO field mappings for each DMO, through the Salesforce CLI session."""
    os.makedirs(os.path.join(out_dir, "mappings"), exist_ok=True)
    for dmo in dmos:
        r = subprocess.run(["sf", "api", "request", "rest", "-o", alias,
                            f"/services/data/v64.0/ssot/data-model-object-mappings?dataspace=default&dmoDeveloperName={dmo}"],
                           capture_output=True, text=True)
        body = r.stdout[r.stdout.find("{"):]
        json.loads(body)   # fail loudly on an error page
        with open(os.path.join(out_dir, "mappings", dmo + ".json"), "w") as f:
            f.write(body)
        print(f"  {dmo}")


def _crm_sources(src_dir, dmo):
    """{dmo field: [{"object": "Case", "field": "Origin"}, ...]} from a saved mapping, or {} without one."""
    path = os.path.join(src_dir, "mappings", dmo + ".json")
    if not os.path.exists(path):
        return {}
    out = {}
    for m in json.load(open(path)).get("objectSourceTargetMaps", []):
        obj = m["sourceEntityDeveloperName"].replace("_Home__dll", "")
        for f in m.get("fieldMappings", []):
            fld = f["sourceFieldDeveloperName"]
            out.setdefault(f["targetFieldDeveloperName"], []).append(
                {"object": obj, "field": fld[:-3] if fld.endswith("__c") else fld})
    return out


class _Tables:
    """Columns per DMO, collected from every data object / logical view member that reads it."""

    def __init__(self):
        self.t = {}

    def add(self, dmo, f):
        cols = self.t.setdefault(dmo, {"Record_Id": {"name": "Record_Id", "dataType": "Text", "isPrimaryKey": True,
                                                     "dmoField": "ssot__Id__c", "label": "Id"}})
        col = _column(f["dataObjectFieldName"])
        if col not in cols:
            cols[col] = {"name": col, "dataType": TYPE_MAP.get(f.get("dataType"), "Text"),
                         "label": f.get("label", col), "dmoField": f["dataObjectFieldName"]}
            if f.get("standardDataObjectFieldName"):
                cols[col]["standardField"] = f["standardDataObjectFieldName"]
        return col

    def contract(self, dmo_of, src_dir):
        out = {}
        for dmo, cols in sorted(self.t.items()):
            crm = _crm_sources(src_dir, dmo)
            for c in cols.values():
                if c["dmoField"] in crm:
                    c["crm"] = crm[c["dmoField"]]
            name = _dmo_table(dmo)
            out[name] = {"schema": SCHEMA_PREFIX + name.lower(), "dmo": dmo, "standardObject": dmo_of.get(dmo),
                         "fields": [cols["Record_Id"]] + sorted((c for k, c in cols.items() if k != "Record_Id"),
                                                                key=lambda c: c["name"])}
        return out


def _to_dlo(obj, fields, tables, dmo_of):
    """One DMO-backed object (a data object or a logical view member) -> a DLO placeholder object."""
    dmo = obj["dataObjectName"]
    dmo_of.setdefault(dmo, obj.get("standardDataObjectName"))
    o = {k: v for k, v in _clean(obj).items() if k not in DMO_ONLY}
    for key in ("semanticDimensions", "semanticMeasurements"):
        kept = []
        for f in o.get(key, []):
            if f["apiName"] not in fields:
                continue
            col = tables.add(dmo, f)
            kept.append({k: v for k, v in dict(f, dataObjectFieldName=col + "__c").items() if k not in DMO_ONLY})
        o[key] = kept
    o.update(dataObjectName="{{DLO:%s}}" % _dmo_table(dmo), dataObjectType="Dlo", shouldIncludeAllFields=False)
    return o


def _lv_needs(m, need):
    """Logical view filters and the joins between a view's members read fields too; the shared trace doesn't
    see them (Sales had none). Without them Queue_lv loses its Is_Queue filter and CSAT its question type."""
    for name in list(need.fields):
        lv = m.lvs.get(name)
        if not lv:
            continue
        for flt in lv.get("filters", []):
            need.field(name, flt["fieldName"].split(".", 1)[-1])
        for r in lv.get("semanticRelationships", []):
            for c in r.get("criteria", []):
                need.field(name, c["leftSemanticFieldApiName"])
                need.field(name, c["rightSemanticFieldApiName"])


def capture(src_dir):
    comps = {}
    for d in DASHBOARDS:
        path = os.path.join(src_dir, d + "_package.json")
        p = json.load(open(path if os.path.exists(path) else os.path.join(src_dir, d + ".json")))
        comps[d] = (p["components"], p.get("requirements", {}))
    m = _Model(comps[DASHBOARDS[0]][0])
    need = _Need(m)
    vizzes, dashboards = {}, {}
    for d, (comp, reqs) in comps.items():
        _trace_dashboard(need, comp, reqs)
        vizzes.update(comp["visualizations"])
        dashboards[d] = comp["dashboard"]
    for _ in range(2):   # second pass: calc-dim joins and view filters may pull in new objects
        _lv_needs(m, need)
        rels = _connect(m, need, hub=HUB, lv_bridges=True)
    if need.unresolved:
        raise SystemExit(f"capture: unresolved references: {sorted(need.unresolved)}")

    tables, dmo_of = _Tables(), {}
    data_objects, logical_views = [], []
    for node in sorted(need.fields):
        if node in m.dos:
            data_objects.append(_to_dlo(m.dos[node], need.fields[node], tables, dmo_of))
            continue
        lv = _clean(m.lvs[node])
        if lv.get("semanticUnions"):
            raise SystemExit(f"capture: union view {node} isn't handled here (see salesinsights/capture.py)")
        lv["semanticDataObjects"] = [
            _to_dlo(mem, need.fields[node], tables, dmo_of) if mem.get("dataObjectType") == "Dmo" else mem
            for mem in m.lvs[node].get("semanticDataObjects", [])]
        lv["semanticDataObjects"] = [{k: v for k, v in _clean(x).items()} for x in lv["semanticDataObjects"]]
        logical_views.append(lv)
    contract = tables.contract(dmo_of, src_dir)

    calcs = [dict(_clean(m.calcs[n]), _kind=m.calc_kind[n]) for n in _calc_order(m, need.calcs)]
    for c in calcs:
        c["expression"] = html.unescape(c.get("expression") or "")
        for old, new in SOURCE_FIXES.get(c["apiName"], []):
            if old not in c["expression"]:
                raise SystemExit(f"capture: source fix for {c['apiName']} no longer applies; review SOURCE_FIXES")
            c["expression"] = c["expression"].replace(old, new)
    sm = m.sm
    package = {
        "source": {"sdm": sm["apiName"], "label": sm["label"], "dashboards": DASHBOARDS},
        "semanticModel": {"label": "Service Insights", "description": sm.get("description", ""),
                          "businessPreferences": sm.get("businessPreferences", ""),
                          "dataObjects": data_objects, "logicalViews": logical_views,
                          "parameters": [_clean(m.params[p]) for p in sorted(need.params)],
                          "calcs": calcs,
                          "relationships": [_clean(r) for r in sorted(rels, key=lambda r: r["apiName"])],
                          "metrics": [_clean(m.metrics[x]) for x in sorted(need.metrics)]},
        "visualizations": {k: vizzes[k] for k in sorted(vizzes)},
        "dashboards": {d: dashboards[d] for d in DASHBOARDS},
    }
    os.makedirs(PKG_DIR, exist_ok=True)
    with open(os.path.join(PKG_DIR, "service_insights_package.json"), "w") as f:
        json.dump(package, f, indent=1, sort_keys=False)
    with open(os.path.join(PKG_DIR, "data_contract.json"), "w") as f:
        json.dump(contract, f, indent=1)

    s = package["semanticModel"]
    print(f"objects: {len(data_objects)} DOs + {len(logical_views)} logical views -> {len(contract)} tables, "
          f"{sum(len(t['fields']) - 1 for t in contract.values())} fields")
    for t, spec in contract.items():
        crm = sorted({s["object"] for f in spec["fields"] for s in f.get("crm", [])})
        print(f"  {t:28} {len(spec['fields']) - 1:3} fields  <- {', '.join(crm) or 'no CRM mapping saved'}")
    print(f"calcs: {len(s['calcs'])}  parameters: {len(s['parameters'])}  metrics: {len(s['metrics'])}  "
          f"relationships: {len(s['relationships'])}")
    print(f"vizzes: {len(vizzes)}  dashboards: {len(dashboards)}")
    print(f"wrote {PKG_DIR}")
    return package, contract
