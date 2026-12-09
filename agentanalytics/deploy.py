"""
Agent Analytics: fill Agentforce Studio's Analytics and Optimization views on any org with Data Cloud + Agentforce,
with AIO's own copy of the observability objects (no SDO QBrix needed).

    python3 -m agentanalytics demos/{slug} draft --customer C --use-case U --agent-name N --problem P [--industry I]
                                                       # [--from-demo slug] [--research quick|detailed|none] [--feedback F]
                                                       # Claude drafts the customer's agent + story (agent_spec.json)
    python3 -m agentanalytics demos/{slug} agent       # publish + activate that agent in the org
    python3 -m agentanalytics demos/{slug} run         # everything after the draft, in order (resumes): prereqs, agent,
                                                       # wait for provisioning, setup, story, check
    python3 -m agentanalytics demos/{slug} preflight   # read-only: Data Cloud, Agentforce, session tracing, the agent, what's set up
    python3 -m agentanalytics demos/{slug} prereqs     # Salesforce's Agent Analytics setup: checks, Session Tracing, Audit and
                                                       # Feedback, permission sets (you + the Platform Integration User), and
                                                       # the Service Agent Analytics app (App Framework) once it's offered
    python3 -m agentanalytics demos/{slug} setup       # one-time per org: tracing on, objects + access, streams, DMO mappings,
                                                       # the agent (Bot) stream, the Quality_Score reference rows
    python3 -m agentanalytics demos/{slug} plan|apply|refresh|redate|full-refresh|verify|reset   # the story (agentobs)
    python3 -m agentanalytics demos/{slug} relink      # links -> record Ids (apply runs it; AIO's streams key on record Id)
    python3 -m agentanalytics demos/{slug} remove      # this demo's rows, then (when no other demo uses them) the mappings,
                                                       # streams, objects and permission set setup created

The demo folder holds obs_config.json (agentobs format: org_alias, agent_api, demo_tag, archetypes). setup writes
"object_prefix": "AIO_" into it. An org that has the QBrix keeps using it: setup says so and changes nothing.
Package: agentanalytics/package/ (python3 -m agentanalytics capture, maintainer-only).
"""

import json
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from org_bootstrap import _sf  # noqa: E402
from agentobs.seed import ObsSeed, QBRIX_PREFIX, objects  # noqa: E402

PKG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "package")
PREFIX = "AIO_"
PERMSET = "AIO_Agent_Analytics"
API = "v62.0"
SETTINGS_API = "68.0"      # the tracing settings deploy only at a current API version ("Not available for deploy")
BOT_STREAM = "BotDefinition_Home"
BOT_MAP = [("Id__c", "ssot__Id__c"), ("DeveloperName__c", "ssot__DeveloperName__c"), ("MasterLabel__c", "ssot__Label__c"),
           ("AgentType__c", "ssot__AgentType__c"), ("SfdcOrganizationId__c", "ssot__ExternalSourceId__c")]
TRACING = {"AgentforceSessionTracing": ("AgentforceSessionTracingSettings", "agentforceSTDMEnabled"),
           "AgentforcePlatformTracing": ("AgentforcePlatformTracingSettings", "enableAgentforcePlatformTracing")}

# The Agent Analytics setup in Salesforce Help (ai.generative_ai_agent_analytics_setup), step by step.
MIN_SDM = (1, 130)                     # Salesforce Standard Data Model package version Agentforce Observability needs
EINSTEIN_AI = ("EinsteinAISettings", {"enableAIFeedbackWithDC": "true"})   # Audit and Feedback (Feedback/RAG DMOs)
USER_PERMSETS = {                      # permission set API name: Setup label (installer + viewer of the apps)
    "CDPAdmin": "Data Cloud Admin", "GenieUserEnhancedSecurity": "Data Cloud User",
    "AgentforceServiceAgentBuilder": "Agentforce Service Agent Configuration",
    "AgentforceInteractionExplorer": "Access Agentforce Optimization", "TableauEinsteinAnalyst": "Tableau Next Platform Analyst"}
PIU_PERMSET = "sfdc_a360_sfcrm_data_extract"   # Data Cloud Salesforce Connector, on the Platform Integration User
APPS = {"service": "sfdc_internal__Service_Agent_Analytics", "employee": "sfdc_internal__Employee_Agent_Analytics"}


def _dlo_field(f):
    """CRM stream fields swap __c for _c (Start_Timestamp__c -> Start_Timestamp_c)."""
    return f[:-3] + "_c" if f.endswith("__c") else f


def package_signature():
    """A fingerprint of the package (objects + Data Cloud wiring): setup redeploys when it changes."""
    import hashlib
    h = hashlib.sha1()
    for root, _, files in sorted(os.walk(PKG)):
        for f in sorted(files):
            if f.endswith((".object", ".json")):
                h.update(f.encode())
                with open(os.path.join(root, f), "rb") as fh:
                    h.update(fh.read())
    return h.hexdigest()[:12]


class AgentAnalytics(ObsSeed):
    def __init__(self, demo_dir):
        super().__init__(demo_dir)
        self.dc = json.load(open(os.path.join(PKG, "datacloud.json")))
        self.cp.setdefault("aa", {"streams": {}, "mappings": {}})
        if self.cfg.get("object_prefix") == PREFIX:
            self._aio_mode()

    def _aio_mode(self):
        """AIO's objects: Service Agent Analytics' session scorers, and the org Id on every row."""
        self.cfg["std_scorers"] = True
        if not self.cfg.get("org_id"):
            self.cfg["org_id"] = self.query("SELECT Id FROM Organization")[0]["Id"]

    @property
    def aa(self):
        return self.cp["aa"]

    # ── read-only ───────────────────────────────────────────────────────────
    def _has_object(self, name):
        st, _ = self.rest("GET", f"/services/data/{API}/sobjects/{name}/describe")
        return st < 300

    def _tracing(self):
        """{setting: bool} read back from the org's metadata."""
        d = tempfile.mkdtemp(prefix="aio_aa_set_")
        try:
            _sf(["project", "retrieve", "start", "-o", self.alias, *sum((["-m", f"Settings:{k}"] for k in TRACING), []),
                 "--target-metadata-dir", "out", "--unzip", "--api-version", SETTINGS_API], cwd=d, timeout=600)
            # run outside the repo: its sfdx-project.json pins an older API version, and these settings then come back empty
            out = {}
            for k, (_, field) in TRACING.items():
                p = next((os.path.join(r, f) for r, _, fs in os.walk(d) for f in fs if f == f"{k}.settings"), None)
                out[k] = bool(p) and f"<{field}>true</{field}>" in open(p).read()
            return out
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def provisioned(self):
        """Session Tracing has finished provisioning: the standard agent session DMO has a source that isn't AIO's.
        Its name varies by org (AiAgentSession__dll on the AIPlatform_AGENT_SESSION_TRACING connector on the Tableau
        Next & Slack org, Agent_Session__dll on a 2026-12 org), so look at the DMO's mappings, not a stream name."""
        st, body = self.rest("GET", f"/services/data/{API}/ssot/data-model-object-mappings?dataspace=default"
                                    "&dmoDeveloperName=ssot__AiAgentSession__dlm")
        maps = (body or {}).get("objectSourceTargetMaps", []) if isinstance(body, dict) else []
        return [m["sourceEntityDeveloperName"] for m in maps if not m["sourceEntityDeveloperName"].startswith(PREFIX)]

    def preflight(self):
        print(f"Agent Analytics on {self.alias} (read-only)")
        st, _ = self.rest("GET", f"/services/data/{API}/ssot/data-streams?limit=1")
        print(f"  Data Cloud: {'yes' if st < 300 else f'no ({st})'}")
        agent = self.cfg["agent_api"]
        planners = self.query(f"SELECT DeveloperName FROM GenAiPlannerDefinition WHERE DeveloperName LIKE '{agent}_v%'")
        print(f"  agent {agent}: {'yes, ' + planners[0]['DeveloperName'] if planners else 'not found (deploy and activate it first)'}")
        for k, on in self._tracing().items():
            print(f"  {k}: {'on' if on else 'off (setup turns it on)'}")
        prov = self.provisioned()
        print(f"  Session Tracing provisioned: {'yes (' + ', '.join(prov) + ')' if prov else 'not yet (run prereqs; Salesforce provisions in the background, ~20 min)'}")
        qbrix = self._has_object(f"{QBRIX_PREFIX}AIAgentSession_v2__c")
        print(f"  SDO Observability QBrix: {'installed (setup leaves it to agentobs)' if qbrix else 'no'}")
        mine = self._has_object(f"{PREFIX}AIAgentSession_v2__c")
        print(f"  AIO observability objects: {'deployed' if mine else 'not yet'}; streams {len(self.aa['streams'])}/11, "
              f"mappings {len([k for k in self.aa['mappings'] if k != 'bot'])}/11, agent (Bot) mapping {'yes' if 'bot' in self.aa['mappings'] else 'no'}")
        return {"data_cloud": st < 300, "agent": bool(planners), "qbrix": qbrix, "objects": mine}

    # ── Salesforce's Agent Analytics prerequisites ───────────────────────────
    def prereqs(self, apps=("service",)):
        """Everything Salesforce Help's Agent Analytics setup asks for, in order. Safe to re-run: each step checks first."""
        print("[checks]")
        st, _ = self.rest("GET", f"/services/data/{API}/ssot/data-streams?limit=1")
        if st >= 300:
            raise SystemExit("Data Cloud isn't provisioned on this org (Agent Analytics needs it).")
        if not self.query("SELECT Id FROM GenAiPlannerDefinition LIMIT 1"):
            raise SystemExit("No agent in this org: create and activate one first.")
        pkg = [r for r in _sf(["data", "query", "--use-tooling-api", "-o", self.alias, "-q",
                               "SELECT SubscriberPackage.Name, SubscriberPackageVersion.MajorVersion, "
                               "SubscriberPackageVersion.MinorVersion FROM InstalledSubscriberPackage"]).get("records", [])
               if r["SubscriberPackage"]["Name"] == "Salesforce Standard Data Model"]
        ver = (pkg[0]["SubscriberPackageVersion"]["MajorVersion"], pkg[0]["SubscriberPackageVersion"]["MinorVersion"]) if pkg else None
        if not ver or ver < MIN_SDM:
            raise SystemExit(f"Salesforce Standard Data Model {ver or 'not installed'}: Agent Analytics needs "
                             f"{MIN_SDM[0]}.{MIN_SDM[1]} or higher (Setup > Installed Packages).")
        print(f"  Data Cloud on, an agent exists, Standard Data Model {ver[0]}.{ver[1]}")
        print("[tracing and feedback]")
        # Through Setup's own toggles: a metadata deploy flips the setting without starting provisioning (AIO Dev,
        # 2026-12-07: on for a day, never provisioned, then "data space is not ready" once AIO's mappings were there).
        state = self._tracing()
        self._setup_toggles([label for label, on in (("Agentforce Session Tracing", state["AgentforceSessionTracing"]),
                                                     ("Audit and Feedback", self._feedback_on())) if not on])
        print("[permission sets]")
        me = _sf(["org", "display", "-o", self.alias]).get("username")
        for ps, label in USER_PERMSETS.items():
            self._grant(ps, label, me)
        piu = self.query("SELECT Username FROM User WHERE Name = 'Platform Integration User' AND IsActive = true LIMIT 1")
        if piu:
            self._grant(PIU_PERMSET, "Data Cloud Salesforce Connector", piu[0]["Username"])
        else:
            print("  ! no active Platform Integration User: CRM data won't reach Data Cloud")
        print("[Agent Analytics apps]")
        for a in apps:
            self._install_app(APPS[a])

    def _grant(self, ps, label, username):
        if not self.query(f"SELECT Id FROM PermissionSet WHERE Name = '{ps}'"):
            print(f"  ! {label} ({ps}) isn't in this org: check the org's licenses")
            return
        if self.query(f"SELECT Id FROM PermissionSetAssignment WHERE PermissionSet.Name = '{ps}' AND Assignee.Username = '{username}'"):
            print(f"  {label} -> {username}: already assigned")
            return
        try:
            _sf(["org", "assign", "permset", "-n", ps, "-b", username, "-o", self.alias])
            print(f"  {label} -> {username}: assigned")
        except RuntimeError as e:
            print(f"  ! {label} -> {username}: {str(e)[:200]}")

    def _feedback_on(self):
        d = tempfile.mkdtemp(prefix="aio_aa_ai_")
        try:
            _sf(["project", "retrieve", "start", "-o", self.alias, "-m", "Settings:EinsteinAI", "--target-metadata-dir", "out",
                 "--unzip", "--api-version", SETTINGS_API], cwd=d, timeout=600)
            p = next((os.path.join(r, f) for r, _, fs in os.walk(d) for f in fs if f == "EinsteinAI.settings"), None)
            return bool(p) and "<enableAIFeedbackWithDC>true</enableAIFeedbackWithDC>" in open(p).read()
        finally:
            shutil.rmtree(d, ignore_errors=True)

    # every toggle on Setup > Einstein Audit, Analytics, and Monitoring Setup, so each switch is matched to its own row
    AUDIT_PAGE = "/lightning/setup/EinsteinFeedbackSetup/home"
    AUDIT_TOGGLES = ["Enable the Agentforce (Default) Agent", "Audit and Feedback", "Knowledge/RAG Quality Data and Metrics",
                     "Enable Conversational Memory for Agentforce", "Agentforce Session Tracing", "Agent Platform Tracing",
                     "Observability Intent Clustering", "Agent Optimizer in Observability", "Agent Health Monitoring"]

    def _setup_toggles(self, labels):
        """Turn on toggles on Setup > Einstein Audit, Analytics, and Monitoring Setup by clicking them, through
        org_bootstrap's Setup toggle clicker (Playwright's Chromium, a CLI login URL, a reload to confirm)."""
        if not labels:
            print("  Session Tracing and Audit and Feedback already on")
            return
        import org_bootstrap
        res = org_bootstrap._click_toggles(self.alias, self.AUDIT_PAGE, labels, self.AUDIT_TOGGLES, False, {})
        for label in labels:
            v = res.get(label, {"status": "not_found"})
            print(f"  {label}: {v['status'].replace('_', ' ')}" + (f" ({v['error']})" if v.get("error") else ""))
        bad = [k for k in labels if res.get(k, {}).get("status") not in ("turned_on", "already_on")]
        if bad:
            raise SystemExit(f"Couldn't turn on {', '.join(bad)} in Setup > Einstein Audit, Analytics, and Monitoring Setup.")
        self.cp["aa"]["setup_toggles"] = labels
        self.save()

    def _enable_feedback(self):
        kind, want = EINSTEIN_AI
        d = tempfile.mkdtemp(prefix="aio_aa_ai_")
        try:
            _sf(["project", "retrieve", "start", "-o", self.alias, "-m", "Settings:EinsteinAI", "--target-metadata-dir", "out",
                 "--unzip", "--api-version", SETTINGS_API], cwd=d, timeout=600)
            p = next((os.path.join(r, f) for r, _, fs in os.walk(d) for f in fs if f == "EinsteinAI.settings"), None)
            xml = open(p).read() if p else ""
        finally:
            shutil.rmtree(d, ignore_errors=True)
        todo = {k: v for k, v in want.items() if f"<{k}>{v}</{k}>" not in xml}
        if not todo:
            print("  Audit and Feedback already on")
            return
        body = "".join(f"<{k}>{v}</{k}>" for k, v in todo.items())
        self._deploy_dir({"settings/EinsteinAI.settings": f'<?xml version="1.0" encoding="UTF-8"?><{kind} xmlns="http://soap.sforce.com/2006/04/metadata">{body}</{kind}>',
                          "package.xml": self._package_xml({"Settings": ["EinsteinAI"]}, SETTINGS_API)}, "Audit and Feedback")

    def _install_app(self, template):
        """Setup > Agent Analytics > Install is an App Framework app made from Salesforce's template."""
        st, apps = self.rest("GET", "/services/data/v66.0/app-framework/apps")
        have = [a for a in (apps or {}).get("apps", []) if a.get("templateSourceId") == template]
        if have:
            print(f"  {have[0]['label']} {have[0].get('templateVersion')}: installed ({have[0].get('applicationStatus')})")
            return have[0]
        st, tpls = self.rest("GET", "/services/data/v66.0/app-framework/templates")
        tpl = next((t for t in (tpls or {}).get("templates", []) if t.get("id") == template or t.get("name") == template), None)
        if not tpl:
            print(f"  {template}: not offered yet. Salesforce lists the Agent Analytics apps once Session Tracing has "
                  "finished provisioning (Setup > Agent Analytics says 'You don't have any templates yet'). Run prereqs again later.")
            return None
        body = {"templateSourceId": template, "label": tpl["label"], "name": tpl["name"].replace("sfdc_internal__", ""),
                "templateValues": {"Can_Continue": True, "isTest": False}}
        st, res = self.rest("POST", "/services/data/v66.0/app-framework/apps", body)
        if st >= 300:
            raise RuntimeError(f"install {template}: {st} {str(res)[:500]}")
        print(f"  {tpl['label']}: install started ({res.get('id')}); it takes a few minutes")
        self.aa.setdefault("installed_apps", []).append(res.get("id"))
        self.save()
        return res

    # ── setup ───────────────────────────────────────────────────────────────
    def setup(self, force=False):
        if self._has_object(f"{QBRIX_PREFIX}AIAgentSession_v2__c") and self.cfg.get("object_prefix") != PREFIX:
            print("This org has the SDO Observability QBrix: its objects and streams are already wired into the agent "
                  "DMOs. Load the story with plan/apply; setup changes nothing.")
            return
        if not force and "streams" not in self.cp["done"] and not self.provisioned():
            raise SystemExit("Session Tracing hasn't finished provisioning: Salesforce's own agent streams aren't there yet. "
                             "Run prereqs, wait until preflight says provisioned, then setup (AIO adds its streams next to "
                             "Salesforce's). --force skips this check.")
        self.prefix, self.obj = PREFIX, objects(PREFIX)   # the reference rows go into AIO's objects
        sig = package_signature()
        if self.aa.get("package_sig") not in (None, sig):   # the package changed: redeploy the objects, check every stream
            print("The package changed since the last setup: deploying the objects again and checking every stream.")
            self.cp["done"] = [d for d in self.cp["done"] if d not in ("objects", "streams", "mappings")]
        steps = [("objects", self._objects), ("access", self._assign),
                 ("streams", self._streams), ("mappings", self._mappings), ("bot", self._bot), ("reference", self._reference)]
        for name, fn in steps:
            if name in self.cp["done"]:
                print(f"[{name}] done")
                continue
            print(f"[{name}]")
            fn()
            self.cp["done"].append(name)
            self.save()
        self.aa["package_sig"] = sig
        self.save()
        if self.cfg.get("object_prefix") != PREFIX:
            self.cfg["object_prefix"] = PREFIX
            self.cfg.pop("std_scorers", None)   # set from the prefix on every run, not saved
            self.cfg.pop("org_id", None)
            json.dump(self.cfg, open(os.path.join(self.dir, "obs_config.json"), "w"), indent=1)
            self._aio_mode()
        self.prefix, self.obj = PREFIX, objects(PREFIX)
        print("Set up. Next: plan, then apply.")

    def _deploy_dir(self, files, label):
        d = tempfile.mkdtemp(prefix="aio_aa_")
        try:
            for rel, text in files.items():
                p = os.path.join(d, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                open(p, "w").write(text)
            _sf(["project", "deploy", "start", "-o", self.alias, "--metadata-dir", d, "--wait", "20"], cwd=d, timeout=1500)
            print(f"  deployed {label}")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    @staticmethod
    def _package_xml(types, version):
        body = "".join(f"<types>{''.join(f'<members>{m}</members>' for m in ms)}<name>{t}</name></types>" for t, ms in types.items())
        return f'<?xml version="1.0" encoding="UTF-8"?><Package xmlns="http://soap.sforce.com/2006/04/metadata">{body}<version>{version}</version></Package>'

    def _enable_tracing(self):
        state = self._tracing()
        todo = [k for k, on in state.items() if not on]
        if not todo:
            print("  session tracing already on")
            return
        files = {f"settings/{k}.settings": f'<?xml version="1.0" encoding="UTF-8"?><{TRACING[k][0]} xmlns="http://soap.sforce.com/2006/04/metadata">'
                                            f"<{TRACING[k][1]}>true</{TRACING[k][1]}></{TRACING[k][0]}>" for k in todo}
        files["package.xml"] = self._package_xml({"Settings": todo}, SETTINGS_API)
        self.cp["aa"]["tracing_was_off"] = todo
        self._deploy_dir(files, "session tracing: " + ", ".join(todo))

    def _objects(self):
        objs = sorted(f[:-len(".object")] for f in os.listdir(os.path.join(PKG, "objects")) if f.endswith(".object"))
        files = {f"objects/{o}.object": open(os.path.join(PKG, "objects", f"{o}.object")).read() for o in objs}
        perms, objp = [], []   # the permission set: every field AIO writes (formulas are read-only), every object
        import re
        for o in objs:
            xml = files[f"objects/{o}.object"]
            for fx in re.findall(r"<fields>(.*?)</fields>", xml, flags=re.S):
                name = re.search(r"<fullName>(.*?)</fullName>", fx).group(1)
                required = "<required>true</required>" in fx
                if name.endswith("__c") and not required:
                    perms.append(f"<fieldPermissions><editable>{'false' if '<formula>' in fx else 'true'}</editable>"
                                 f"<field>{o}.{name}</field><readable>true</readable></fieldPermissions>")
            objp.append(f"<objectPermissions><allowCreate>true</allowCreate><allowDelete>true</allowDelete><allowEdit>true</allowEdit>"
                        f"<allowRead>true</allowRead><modifyAllRecords>true</modifyAllRecords><object>{o}</object>"
                        f"<viewAllRecords>true</viewAllRecords></objectPermissions>")
        files[f"permissionsets/{PERMSET}.permissionset"] = (   # elements grouped by type, in schema order
            f'<?xml version="1.0" encoding="UTF-8"?><PermissionSet xmlns="http://soap.sforce.com/2006/04/metadata">{"".join(perms)}'
            f"<label>AIO Agent Analytics</label>{''.join(objp)}</PermissionSet>")
        files["package.xml"] = self._package_xml({"CustomObject": objs, "PermissionSet": [PERMSET]}, "64.0")
        self._deploy_dir(files, f"{len(objs)} objects + permission set {PERMSET}")

    def _assign(self):
        me = _sf(["org", "display", "-o", self.alias]).get("username")
        if self.query(f"SELECT Id FROM PermissionSetAssignment WHERE PermissionSet.Name = '{PERMSET}' AND Assignee.Username = '{me}'"):
            print(f"  {PERMSET} already assigned")
            return
        try:
            _sf(["org", "assign", "permset", "-n", PERMSET, "-o", self.alias])
        except RuntimeError as e:
            if "duplicate" not in str(e).lower():
                raise
        print(f"  {PERMSET} assigned to the running user")

    def _category(self, spec):
        """The stream's category must match its DMO's on this org ("Cannot map DLO type : Profile , to DMO type :
        Engagement"). Session Tracing's own provisioning makes the session and step DMOs Engagement on a new org,
        where the QBrix made them Profile on the Tableau Next & Slack org, so read the DMO, not the package."""
        st, body = self.rest("GET", f"/services/data/{API}/ssot/data-model-objects/{spec['dmo']}?dataspace=default")
        body = body[0] if isinstance(body, list) and body else body
        cat = str((body or {}).get("category") or "").title() if isinstance(body, dict) else ""
        return cat if cat in ("Engagement", "Profile", "Other") else spec["category"]

    @staticmethod
    def _event_field(spec):
        if spec.get("eventDateTimeFieldName"):
            return spec["eventDateTimeFieldName"]
        names = [f["name"] for f in spec["sourceFields"] if f["dataType"] == "DateTime"]
        for want in ("Start_Timestamp__c", "Created_Timestamp__c", "Message_Sent_Timestamp__c"):
            if want in names:
                return _dlo_field(want)
        return None

    def _stream_payload(self, obj, spec, category):
        reps = [{"name": "Id", "label": "Id", "dataType": "Text", "isPrimaryKey": True}]
        reps += [{"name": _dlo_field(f["name"]), "label": _dlo_field(f["name"]), "dataType": f["dataType"], "isPrimaryKey": False}
                 for f in spec["sourceFields"] if f["name"] != "Id"]
        info = {"label": f"{obj[:-3]}_Home", "category": category, "dataspaceInfo": [{"name": "default"}],
                "recordModifiedFieldName": "SystemModstamp", "dataLakeFieldInputRepresentations": reps}
        if category == "Engagement":
            ev = self._event_field(spec)
            if not ev:
                raise RuntimeError(f"{obj}: an Engagement stream needs a date-time field, and the package has none")
            info["eventDateTimeFieldName"] = ev
        name = (obj[:-3] + "_Home")[:40]
        return {"name": name, "label": name, "datastreamType": "SFDC",
                "connectorInfo": {"connectorType": "SalesforceDotCom",
                                  "connectorDetails": {"name": "SalesforceDotCom_Home", "sourceObject": obj}},
                "dataLakeObjectInfo": info}

    def _unmap(self, key, dmo):
        """Delete AIO's mapping into a DMO, only while another source feeds it (Data Cloud refuses a DMO's last one)."""
        dev = self.aa["mappings"].get(key)
        st, body = self.rest("GET", f"/services/data/{API}/ssot/data-model-object-mappings?dataspace=default&dmoDeveloperName={dmo}")
        sources = [m["sourceEntityDeveloperName"] for m in (body or {}).get("objectSourceTargetMaps", [])] if isinstance(body, dict) else []
        if len(sources) <= 1:
            return False
        st, body = self.rest("DELETE", f"/services/data/{API}/ssot/data-model-object-mappings/{dev}?dataspace=default")
        if st >= 300:
            raise RuntimeError(f"couldn't delete mapping {dev}: {st} {str(body)[:300]}")
        self.aa["mappings"].pop(key)
        if dev in self.aa.get("created_mappings", []):
            self.aa["created_mappings"].remove(dev)
        self.save()
        return True

    def _drop_stream(self, name):
        """Delete one of AIO's own unmapped streams and wait until it's gone (a stream that's still deleting blocks
        a new one with the same name)."""
        st, body = self.rest("DELETE", f"/services/data/{API}/ssot/data-streams/{name}?shouldDeleteDataLakeObject=true")
        if st >= 300:
            raise RuntimeError(f"couldn't delete stream {name}: {st} {str(body)[:300]}")
        for _ in range(60):
            st, _ = self.rest("GET", f"/services/data/{API}/ssot/data-streams/{name}")
            if st == 404 or st >= 400:
                return
            time.sleep(10)
        raise RuntimeError(f"stream {name} is still being deleted after 10 minutes")

    def _streams(self):
        for obj, spec in sorted(self.dc.items()):
            category = self._category(spec)
            have = self.aa["streams"].get(obj)
            if have:
                st, cur = self.rest("GET", f"/services/data/{API}/ssot/data-streams/{have['stream']}")
                cur = cur if isinstance(cur, dict) else {}
                cur_cat = str((cur.get("dataLakeObjectInfo") or {}).get("category") or "").title()
                cur_fields = {f.get("name") for f in cur.get("sourceFields") or []}
                missing = [f["name"] for f in spec["sourceFields"] if f["name"] not in cur_fields]
                if (cur_cat == category and not missing) or have["stream"] not in self.aa.get("created_streams", []):
                    continue
                why = f"is {cur_cat}, its DMO is {category}" if cur_cat != category else f"lacks {', '.join(missing)}"
                if obj in self.aa["mappings"] and not self._unmap(obj, spec["dmo"]):
                    print(f"  ! stream {have['stream']} {why}, but its mapping is the DMO's only source: left as is")
                    continue
                print(f"  stream {have['stream']} {why}: recreating it")
                self._drop_stream(have["stream"])
                self.aa["streams"].pop(obj)
                self.aa["created_streams"].remove(have["stream"])
                self.save()
            body = self._stream_payload(obj, spec, category)
            st, res = self.rest("GET", f"/services/data/{API}/ssot/data-streams/{body['name']}")
            if st >= 300:
                st, res = self.rest("POST", f"/services/data/{API}/ssot/data-streams", body)
                if st >= 300:
                    raise RuntimeError(f"stream for {obj}: {st} {str(res)[:500]}")
                res = res[0] if isinstance(res, list) else res
                self.aa.setdefault("created_streams", []).append(res["name"])
            self.aa["streams"][obj] = {"stream": res["name"], "dlo": res["dataLakeObjectInfo"]["name"]}
            self.save()
            print(f"  stream {res['name']} ({category})")
        self._wait_active([s["stream"] for s in self.aa["streams"].values()])

    def _wait_active(self, names):
        for n in names:
            for _ in range(60):
                st, body = self.rest("GET", f"/services/data/{API}/ssot/data-streams/{n}")
                if (body or {}).get("dataLakeObjectInfo", {}).get("status") == "ACTIVE":
                    break
                time.sleep(10)
            else:
                raise RuntimeError(f"{n} never reached ACTIVE")

    def _map(self, key, dlo, dmo, pairs):
        st, body = self.rest("GET", f"/services/data/{API}/ssot/data-model-object-mappings?dataspace=default&dmoDeveloperName={dmo}")
        mine = [m for m in (body or {}).get("objectSourceTargetMaps", []) if m["sourceEntityDeveloperName"] == dlo] if isinstance(body, dict) else []
        if mine:
            self.aa["mappings"][key] = mine[0]["developerName"]
        else:
            payload = {"sourceEntityDeveloperName": dlo, "targetEntityDeveloperName": dmo,
                       "fieldMapping": [{"sourceFieldDeveloperName": s, "targetFieldDeveloperName": t} for s, t in pairs]}
            st, body = self.rest("POST", f"/services/data/{API}/ssot/data-model-object-mappings?dataspace=default", payload)
            if st >= 300:
                raise RuntimeError(f"mapping {dlo} -> {dmo}: {st} {str(body)[:500]}")
            self.aa["mappings"][key] = body["developerName"]
            self.aa.setdefault("created_mappings", []).append(body["developerName"])
        self.save()
        print(f"  {dlo} -> {dmo}")

    def _mappings(self):
        for obj, spec in sorted(self.dc.items()):
            if obj not in self.aa["mappings"]:
                self._map(obj, self.aa["streams"][obj]["dlo"], spec["dmo"],
                          [(f["sourceFieldDeveloperName"], f["targetFieldDeveloperName"]) for f in spec["fieldMapping"]])

    def _bot(self):
        """ssot__Bot__dlm: Optimization joins sessions to the agent's row. Orgs get it from a CRM stream on BotDefinition."""
        st, res = self.rest("GET", f"/services/data/{API}/ssot/data-streams/{BOT_STREAM}")
        if st >= 300:
            fields = [("DeveloperName", "Text"), ("MasterLabel", "Text"), ("AgentType", "Text"),
                      ("SystemModstamp", "DateTime"), ("IsDeleted", "Text")]
            body = {"name": BOT_STREAM, "label": BOT_STREAM, "datastreamType": "SFDC",
                    "connectorInfo": {"connectorType": "SalesforceDotCom",
                                      "connectorDetails": {"name": "SalesforceDotCom_Home", "sourceObject": "BotDefinition"}},
                    "dataLakeObjectInfo": {"label": BOT_STREAM, "category": "Other", "dataspaceInfo": [{"name": "default"}],
                                           "recordModifiedFieldName": "SystemModstamp",
                                           "dataLakeFieldInputRepresentations": [{"name": "Id", "label": "Id", "dataType": "Text", "isPrimaryKey": True}] +
                                           [{"name": n, "label": n, "dataType": t, "isPrimaryKey": False} for n, t in fields]}}
            st, res = self.rest("POST", f"/services/data/{API}/ssot/data-streams", body)
            if st >= 300:
                raise RuntimeError(f"stream {BOT_STREAM}: {st} {str(res)[:500]}")
            res = res[0] if isinstance(res, list) else res
            self.aa.setdefault("created_streams", []).append(res["name"])
            self._wait_active([res["name"]])
        self.aa["bot"] = {"stream": res["name"], "dlo": res["dataLakeObjectInfo"]["name"]}
        self._map("bot", self.aa["bot"]["dlo"], "ssot__Bot__dlm", BOT_MAP)
        self.rest("POST", f"/services/data/{API}/ssot/data-streams/{res['name']}/actions/run", {})

    def _reference(self):
        ref = json.load(open(os.path.join(PKG, "reference.json")))
        for k in ("td", "tag"):
            obj = self.obj[k]
            have = {r["External_ID__c"] for r in self.query(f"SELECT External_ID__c FROM {obj}")}
            todo = [r for r in ref[k] if r["External_ID__c"] not in have]
            self.bulk("import", obj, todo) if todo else print(f"  {obj}: reference rows already there")

    # ── links: External ID keys -> record Ids ────────────────────────────────
    # The QBrix's data kit keys each DMO row on External_ID__c, so links holding those keys join. AIO's CRM streams
    # can only key on the record Id (Data Cloud: "only the field Id may be a primaryKey"), so after a load every link
    # field is rewritten to the linked record's Id, as serviceinsights does for its survey links.
    # each link field and the object it points at: the generator reuses keys across objects (a moment interaction's
    # External_ID__c is its interaction's), so one pooled key lookup sent interaction links to moment interactions
    LINK_TARGETS = {"AI_Agent_Session__c": "sess", "AI_Agent_Session_Id__c": "sess", "Previous_Session_Id__c": "sess",
                    "AI_Agent_Session_Participant__c": "part", "AI_Agent_Interaction__c": "inter", "Interaction_Id__c": "inter",
                    "Previous_Interaction__c": "inter", "Previous_Step__c": "step", "Parent_Message__c": "msg",
                    "AI_Agent_Moment_Id__c": "mom", "AI_Agent_Tag_Id__c": "tag", "AI_Agent_Tag_Definition_Id__c": "td",
                    "AI_Agent_Tag_Definition_Association_Id__c": "tda"}

    def relink(self):
        """Rewrite every link from an External ID key to the record Id of the object it points at. A link that already
        holds a record Id is mapped back through that record's External ID, so a run that went wrong repairs itself."""
        if self.prefix != PREFIX:
            return   # QBrix objects key on External_ID__c already
        by_obj, ext_of = {}, {}
        for k, o in self.obj.items():
            rows = self.query(f"SELECT Id, External_ID__c FROM {o} WHERE External_ID__c != null")
            by_obj[k] = {r["External_ID__c"]: r["Id"] for r in rows}
            ext_of.update({r["Id"]: r["External_ID__c"] for r in rows})
        for k, o in self.obj.items():   # every row: the objects are AIO's own, and the reference tags carry no demo tag
            st, desc = self.rest("GET", f"/services/data/{API}/sobjects/{o}/describe")
            have = [f["name"] for f in (desc or {}).get("fields", []) if f["name"] in self.LINK_TARGETS]
            stamp = self.cfg.get("org_id")
            upd = []
            cols = ", ".join(["Id", "External_Source_Id__c"] + have)
            for r in self.query(f"SELECT {cols} FROM {o}"):
                ch = {"External_Source_Id__c": stamp} if stamp and r.get("External_Source_Id__c") != stamp else {}
                for f in have:
                    v = r.get(f)
                    if not v:
                        continue
                    key = ext_of.get(v, v)
                    want = by_obj[self.LINK_TARGETS[f]].get(key)
                    if want and want != v:
                        ch[f] = want
                if ch:
                    upd.append({"Id": r["Id"], **ch})
            for i in range(0, len(upd), 5000):
                self.bulk("update", o, upd[i:i + 5000])
            if not upd:
                print(f"  {o}: links already right")

    def apply(self):
        super().apply()
        if self.prefix == PREFIX:
            print("Relinking (External ID keys -> record Ids):")
            self.relink()
            # the load's own sync is usually still running, and a run requested now is dropped: wait, then sync the
            # relinked rows (else Data Cloud keeps the External ID keys and nothing joins)
            self.wait_idle()
            self.refresh()

    def wait_idle(self, timeout=1200):
        busy = ("PENDING", "IN_PROGRESS", "PROCESSING")
        deadline = time.time() + timeout
        while time.time() < deadline:
            rows = self.query(f"SELECT Name, ImportRunStatus FROM DataStream WHERE Name LIKE '{self.stream_prefix}%'")
            running = [r["Name"] for r in rows if r["ImportRunStatus"] in busy]
            if not running:
                return
            print(f"  waiting for {len(running)} stream(s) to finish syncing...")
            time.sleep(30)
        print("  ! streams still syncing after 20 minutes; run `refresh` once they finish")

    # ── remove ──────────────────────────────────────────────────────────────
    def remove(self):
        """This demo's rows; then, when no other demo uses them, AIO's mappings, streams, objects and permission set.
        Data Cloud won't delete a DMO's last mapping ("DMO is mapped to only one DLO ... cannot be removed"), and a
        stream can't be deleted while it's mapped, so AIO's part only comes out while Salesforce's own session-tracing
        source is mapped into the same DMO. Every delete is checked; nothing is reported removed that wasn't."""
        self.reset()
        others = self.query(f"SELECT COUNT(Id) n FROM {self.obj['sess']}")[0]["n"]
        if others:
            print(f"Keeping the objects and streams: {others} sessions from other demos still use them.")
            return
        sole = []
        for key, dev in self.aa.get("mappings", {}).items():
            dmo = "ssot__Bot__dlm" if key == "bot" else self.dc[key]["dmo"]
            st, body = self.rest("GET", f"/services/data/{API}/ssot/data-model-object-mappings?dataspace=default&dmoDeveloperName={dmo}")
            sources = [m["sourceEntityDeveloperName"] for m in (body or {}).get("objectSourceTargetMaps", [])] if isinstance(body, dict) else []
            if len(sources) <= 1:
                sole.append(dmo)
        if sole:
            raise SystemExit("Not removing anything else: AIO's stream is the only source of " + ", ".join(sorted(sole)) +
                             ", and Data Cloud won't delete a DMO's last mapping. This happens when setup ran before "
                             "Session Tracing finished provisioning (setup now refuses to). The synthetic rows are deleted.")
        failed = []
        for key, dev in list(self.aa.get("mappings", {}).items()):
            if dev not in self.aa.get("created_mappings", []):
                continue
            st, body = self.rest("DELETE", f"/services/data/{API}/ssot/data-model-object-mappings/{dev}?dataspace=default")
            print(f"  mapping {dev}: {st}")
            if st >= 300:
                failed.append(f"mapping {dev}: {st} {str(body)[:200]}")
            else:
                self.aa["mappings"].pop(key)
                self.save()
        for n in list(self.aa.get("created_streams", [])):
            st, body = self.rest("DELETE", f"/services/data/{API}/ssot/data-streams/{n}?shouldDeleteDataLakeObject=true")
            print(f"  stream {n}: {st}")
            if st >= 300:
                failed.append(f"stream {n}: {st} {str(body)[:200]}")
            else:
                self.aa["created_streams"].remove(n)
                self.save()
        if failed:
            raise SystemExit("Stopped before deleting the objects (their streams still need them):\n  " + "\n  ".join(failed))
        for a in self.query(f"SELECT Id FROM PermissionSetAssignment WHERE PermissionSet.Name = '{PERMSET}'"):
            _sf(["data", "delete", "record", "-s", "PermissionSetAssignment", "-i", a["Id"], "-o", self.alias])
        d = tempfile.mkdtemp(prefix="aio_aa_rm_")
        try:
            open(os.path.join(d, "package.xml"), "w").write(self._package_xml({}, "64.0"))
            open(os.path.join(d, "destructiveChanges.xml"), "w").write(
                self._package_xml({"CustomObject": sorted(self.dc), "PermissionSet": [PERMSET]}, "64.0"))
            _sf(["project", "deploy", "start", "--metadata-dir", d, "-o", self.alias, "--wait", "20"], cwd=d, timeout=1500)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        left = [o for o in sorted(self.dc) if self._has_object(o)]
        if left:
            raise SystemExit(f"These objects are still in the org: {left}")
        print("Removed the AIO observability objects, streams, mappings and permission set. Session tracing stays on.")
        self.cp["aa"] = {"streams": {}, "mappings": {}}
        self.cp["done"] = [s for s in self.cp["done"] if s not in ("tracing", "objects", "access", "streams", "mappings", "bot", "reference")]
        self.save()


    # ── the whole run ───────────────────────────────────────────────────────
    def agent_active(self):
        return bool(self.query(f"SELECT Id FROM GenAiPlannerDefinition WHERE DeveloperName LIKE '{self.cfg['agent_api']}_v%'"))

    def wait_provisioned(self, timeout=3600):
        """Salesforce provisions Session Tracing in the background (about 20 minutes on a new org)."""
        deadline = time.time() + timeout
        while not self.provisioned():
            if time.time() > deadline:
                raise SystemExit(f"Session Tracing still isn't provisioned after {timeout // 60} minutes. Check Setup > "
                                 "Einstein Audit, Analytics, and Monitoring Setup, then run this again (it resumes).")
            print("  waiting for Salesforce to provision Session Tracing (about 20 minutes on a new org)...", flush=True)
            time.sleep(60)
        print(f"  provisioned ({', '.join(self.provisioned())})")

    def dashboard_metrics(self):
        """The Service Agent Analytics tiles' own metrics (their hidden filters included), read through the gateway."""
        st, body = self.rest("GET", "/services/data/v66.0/ssot/semantic/models?limit=200")
        ext = [m["apiName"] for m in (body or {}).get("items", []) if m["apiName"].startswith("Service_Agent_Analytics_Extension")]
        if not ext:
            return {}
        out = {}
        for name in ("Deflection_Rate", "Escalation_Rate", "Abandonment_Rate", "Engagement_Rate"):
            st, r = self.rest("POST", "/services/data/v65.0/semantic-engine/gateway",
                              {"semanticModelApiName": ext[0], "dataspace": "default",
                               "structuredMetricQuery": {"modelApiName": ext[0], "submetricDefinition": {"metricApiName": f"{name}_mtc"}}})
            rows = (((r or {}).get("queryResults") or {}).get("queryData") or {}).get("rows") if isinstance(r, dict) else None
            if rows and rows[0].get("values"):
                out[name.replace("_", " ")] = rows[0]["values"][0]
        return out

    def run(self):
        """Everything after the draft: Salesforce's setup, the agent, AIO's data, the story, the check. Resumes."""
        if not os.path.exists(os.path.join(self.dir, "agent_spec.json")):
            raise SystemExit("No agent drafted yet: run `draft` first (or the Web UI page's Draft).")
        print("1/6 Salesforce's Agent Analytics setup")
        self.prereqs()
        print("2/6 the agent")
        if self.agent_active():
            print(f"  {self.cfg['agent_api']} is active")
        else:
            from agentanalytics import story
            story.publish(self.dir, self.alias)
        print("3/6 Session Tracing provisioning")
        self.wait_provisioned()
        self.prereqs()   # the Service Agent Analytics app is offered once provisioning is done
        print("4/6 AIO's objects, streams and mappings")
        self.setup()
        print("5/6 the story")
        loaded = self.query(f"SELECT COUNT(Id) n FROM {self.obj['sess']} WHERE Demo_Identifier__c = '{self.cfg['demo_tag']}'")[0]["n"]
        if loaded:
            print(f"  {loaded} sessions already loaded")
        else:
            self.apply()
        self.wait_idle(1800)
        print("6/6 check")
        self.verify()
        m = self.dashboard_metrics()
        if m:
            print("Service Agent Analytics (last 30 days, all agents): " +
                  ", ".join(f"{k} {v:.1%}" for k, v in m.items() if isinstance(v, (int, float))))
        self.cp["run_done"] = time.strftime("%Y-%m-%d %H:%M")
        self.save()
        print("Done. Open Agentforce Studio > Observe > Analytics and Sessions & Intents, and pick the agent.")


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    cmd = argv[1]
    if cmd == "draft":   # before an org or a story exists: the customer's agent and story
        from agentanalytics import story
        opt = lambda k, d="": argv[argv.index(k) + 1] if k in argv else d
        story.draft(argv[0], opt("--customer"), opt("--use-case"), opt("--agent-name"), opt("--problem"),
                    industry=opt("--industry"), from_demo=opt("--from-demo") or None, research=opt("--research", "quick"),
                    feedback=opt("--feedback") or None)
        return
    a = AgentAnalytics(argv[0])   # loads into AIO_ objects once setup has written object_prefix into obs_config.json
    if cmd == "agent":
        from agentanalytics import story
        story.publish(a.dir, a.alias)
        return
    if cmd == "setup":
        a.setup(force="--force" in argv)
    elif cmd == "run":
        a.run()
    elif cmd in ("preflight", "prereqs", "remove", "plan", "apply", "refresh", "redate", "verify", "reset", "relink"):
        getattr(a, cmd)()
    elif cmd == "facts":
        print(json.dumps(a.facts(), indent=1))
    elif cmd == "full-refresh":
        a.full_refresh()
    else:
        sys.exit(f"Unknown command {cmd!r}.\n{__doc__}")
