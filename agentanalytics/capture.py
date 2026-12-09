"""
Capture: the SDO Agentforce Observability QBrix -> AIO's own portable copy (agentanalytics/package/).

Maintainer-only and read-only on the source org. Run again if the QBrix changes.

    python3 -m agentanalytics capture --alias tab-next-and-slack-org-yvh6i7

Writes:
  package/objects/AIO_<name>__c.object   the 11 observability objects, renamed from SDO_Analytics_<name>__c, labels
                                         prefixed "AIO", without the QBrix's record-page overrides and VoiceCall lookup
  package/datacloud.json                 per object: the CRM stream (category, source fields, event and modified
                                         fields) and its field mapping onto the standard agent DMO
  package/reference.json                 the Quality_Score tag definition and its tag values 1-5 (the rows the
                                         synthetic sessions' quality tags point at)

How the source org is wired (2026-12-07): each standard agent DMO (ssot__AiAgentSession__dlm, ...) has the
platform's session-tracing DLO plus the QBrix's custom-object stream as sources. AIO adds its own stream the same way.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "package")
SRC_PREFIX, AIO_PREFIX = "SDO_Analytics_", "AIO_"
DROP_FIELDS = {"Related_Voice_Call__c"}            # a lookup to VoiceCall, which other orgs may not have; not mapped
SYSTEM_MAPS = ("KQ_", "DataSource__c", "DataSourceObject__c", "SfdcOrganizationId")   # Data Cloud adds these mappings itself
SYSTEM_SOURCE = {"SfdcOrganizationId"}   # the QBrix data kit fills it in; a plain CRM stream rejects it as a source field
QUALITY_DEF = "Quality_Score"
# fields the QBrix lacks but Service Agent Analytics reads: its outcome calcs find Salesforce's session scorers
# (std_Deflection_Score, ...) by the tag definition's ssot__SourceTagReferenceName__c
EXTRA_FIELDS = {"AIO_AIAgentTagDefinition_v2__c": [("Source_Tag_Reference__c", "Source Tag Reference", "ssot__SourceTagReferenceName__c")]}
# on every object: the org Id, which the QBrix's data kit fills from SfdcOrganizationId (a plain CRM stream can't).
# Service Agent Analytics keeps only sessions and participants whose ExternalSourceId is the org's, and joins
# participant to Bot on it, so without it every metric reads empty
EXTRA_COMMON = [("External_Source_Id__c", "External Source Id", "ssot__ExternalSourceId__c")]


def _json(r):
    import sys
    sys.path.insert(0, ROOT)
    from org_bootstrap import cli_text
    t = cli_text(r).strip()
    starts = [i for i in (t.find("{"), t.find("[")) if i >= 0]
    return json.loads(t[min(starts):]) if starts else {}


def _rest(alias, path):
    return _json(subprocess.run(["sf", "api", "request", "rest", path, "-o", alias], capture_output=True, text=True))


def _query(alias, soql):
    r = _json(subprocess.run(["sf", "data", "query", "-o", alias, "-q", soql, "--json"], capture_output=True, text=True))
    return (r.get("result") or {}).get("records") or []


def aio_name(src):
    """SDO_Analytics_AIAgentSession_v2__c -> AIO_AIAgentSession_v2__c"""
    return AIO_PREFIX + src[len(SRC_PREFIX):]


def _clean_object(xml):
    xml = re.sub(r"\s*<actionOverrides>(?:(?!</actionOverrides>).)*?<type>Flexipage</type>.*?</actionOverrides>", "", xml, flags=re.S)
    for el in ("listViews", "searchLayouts", "compactLayouts", "compactLayoutAssignment"):   # UI only, and they name dropped fields
        xml = re.sub(rf"\s*<{el}>.*?</{el}>", "", xml, flags=re.S)
    for f in DROP_FIELDS:
        xml = re.sub(rf"\s*<fields>\s*<fullName>{f}</fullName>.*?</fields>", "", xml, flags=re.S)
    xml = re.sub(r"<pluralLabel>(?!AIO )", "<pluralLabel>AIO ", xml)
    # prefix the object's own label: the top-level <label>, not those inside fields, list views or the name field
    out, depth_tags = [], ("fields", "listViews", "nameField", "searchLayouts", "actionOverrides", "compactLayouts")
    stack = []
    for tok in re.split(r"(<[^>]+>)", xml):
        m = re.match(r"<(/?)(\w+)", tok)
        if m and m.group(2) in depth_tags:
            if m.group(1):
                stack.pop() if stack else None
            elif not tok.endswith("/>"):
                stack.append(m.group(2))
        out.append(tok)
        if tok == "<label>" and not stack:
            out.append("AIO ")
    return "".join(out).replace("<label>AIO AIO ", "<label>AIO ")


def run(alias):
    names = [n for n in _rest(alias, "/services/data/v62.0/sobjects").get("sobjects", [])
             if n["name"].startswith(SRC_PREFIX + "AI") or n["name"].startswith(SRC_PREFIX + "Ai")]
    objs = sorted(n["name"] for n in names if n["name"].endswith("_v2__c"))
    if len(objs) != 11:
        raise SystemExit(f"Expected the 11 QBrix observability objects, found {len(objs)}: {objs}")
    shutil.rmtree(os.path.join(PKG, "objects"), ignore_errors=True)
    os.makedirs(os.path.join(PKG, "objects"))
    tmp = tempfile.mkdtemp(prefix="aio_aa_cap_")
    try:
        for o in objs:   # one at a time: a batch retrieve of these objects comes back empty
            d = os.path.join(tmp, o)
            subprocess.run(["sf", "project", "retrieve", "start", "-o", alias, "-m", f"CustomObject:{o}",
                            "--target-metadata-dir", d, "--unzip"], capture_output=True, text=True)
            src = next((os.path.join(r, f) for r, _, fs in os.walk(d) for f in fs if f.endswith(".object")), None)
            if not src:
                raise SystemExit(f"Couldn't retrieve {o}")
            xml = _clean_object(open(src).read())
            for name, label, _ in EXTRA_FIELDS.get(aio_name(o), []) + EXTRA_COMMON:
                if f"<fullName>{name}</fullName>" not in xml:
                    xml = xml.replace("<fields>", f"<fields>\n        <fullName>{name}</fullName>\n        <externalId>false</externalId>\n"
                                                  f"        <label>{label}</label>\n        <length>255</length>\n        <required>false</required>\n"
                                                  f"        <type>Text</type>\n        <unique>false</unique>\n    </fields>\n    <fields>", 1)
            open(os.path.join(PKG, "objects", aio_name(o).replace("__c", "__c.object")), "w").write(xml)
            print(f"  {o} -> {aio_name(o)}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    streams = [s for s in _rest(alias, "/services/data/v62.0/ssot/data-streams?limit=200").get("dataStreams", [])
               if (s.get("connectorInfo") or {}).get("connectorDetails", {}).get("sourceObject") in objs]
    dc = {}
    for s in streams:
        full = _rest(alias, f"/services/data/v62.0/ssot/data-streams/{s['name']}")
        obj = full["connectorInfo"]["connectorDetails"]["sourceObject"]
        dlo = full["dataLakeObjectInfo"]
        dlo_detail = (_rest(alias, f"/services/data/v62.0/ssot/data-lake-objects/{dlo['name']}").get("dataLakeObjects") or [{}])[0]
        dmo_map = None
        for t in _dmos_for(alias, dlo["name"]):
            dmo_map = t
        if not dmo_map:
            raise SystemExit(f"No DMO mapping found for {dlo['name']}")
        dc[aio_name(obj)] = {
            "source": obj, "category": dlo["category"], "eventDateTimeFieldName": dlo.get("eventDateTimeFieldName"),
            "recordModifiedFieldName": dlo.get("recordModifiedFieldName") or "SystemModstamp",
            "sourceFields": [{"name": f["name"], "dataType": f["datatype"]} for f in full.get("sourceFields", [])
                             if f["name"] not in DROP_FIELDS | SYSTEM_SOURCE],
            "dlo_fields": [{k: f[k] for k in ("name", "label", "dataType", "isPrimaryKey")}
                           for f in dlo_detail.get("dataLakeFieldInfoRepresentation", [])],
            "dmo": dmo_map["targetEntityDeveloperName"],
            "fieldMapping": [{"sourceFieldDeveloperName": f["sourceFieldDeveloperName"], "targetFieldDeveloperName": f["targetFieldDeveloperName"]}
                             for f in dmo_map["fieldMappings"] if not f["sourceFieldDeveloperName"].startswith(SYSTEM_MAPS)
                             and f["sourceFieldDeveloperName"] not in {d[:-3] + "_c__c" for d in DROP_FIELDS}],
        }
        for name, _, target in EXTRA_FIELDS.get(aio_name(obj), []) + EXTRA_COMMON:
            dc[aio_name(obj)]["sourceFields"].append({"name": name, "dataType": "Text"})
            dc[aio_name(obj)]["fieldMapping"].append({"sourceFieldDeveloperName": name[:-3] + "_c__c", "targetFieldDeveloperName": target})
        print(f"  {s['name']}: {dlo['category']}, {len(dc[aio_name(obj)]['fieldMapping'])} fields -> {dmo_map['targetEntityDeveloperName']}")
    json.dump(dc, open(os.path.join(PKG, "datacloud.json"), "w"), indent=1, sort_keys=True)

    td, tag = SRC_PREFIX + "AIAgentTagDefinition_v2__c", SRC_PREFIX + "AIAgentTag_v2__c"
    fields = lambda o: [f["name"] for f in _rest(alias, f"/services/data/v62.0/sobjects/{o}/describe")["fields"]
                        if f.get("createable") and f["name"].endswith("__c") and f["name"] not in DROP_FIELDS]
    qdef = _query(alias, f"SELECT {', '.join(fields(td))} FROM {td} WHERE Developer_Name__c = '{QUALITY_DEF}' LIMIT 1")
    if not qdef:
        raise SystemExit("No Quality_Score tag definition in the source org")
    key = qdef[0]["External_ID__c"]
    qtags = _query(alias, f"SELECT {', '.join(fields(tag))} FROM {tag} WHERE AI_Agent_Tag_Definition_Id__c = '{key}' ORDER BY Value__c")
    strip = lambda r: {k: v for k, v in r.items() if k != "attributes" and v is not None}
    json.dump({"td": [strip(qdef[0])], "tag": [strip(r) for r in qtags]}, open(os.path.join(PKG, "reference.json"), "w"), indent=1)
    print(f"  reference rows: Quality_Score + {len(qtags)} tag values")


def _dmos_for(alias, dlo):
    """The mappings from one DLO (the mappings endpoint lists by DMO, so walk the standard agent DMOs)."""
    for d in ("Session", "SessionParticipant", "Interaction", "InteractionMessage", "InteractionStep", "Moment",
              "MomentInteraction", "Tag", "TagAssociation", "TagDefinition", "TagDefinitionAssociation"):
        r = _rest(alias, f"/services/data/v62.0/ssot/data-model-object-mappings?dataspace=default&dmoDeveloperName=ssot__AiAgent{d}__dlm")
        for m in (r.get("objectSourceTargetMaps") or []) if isinstance(r, dict) else []:
            if m["sourceEntityDeveloperName"] == dlo:
                yield m
