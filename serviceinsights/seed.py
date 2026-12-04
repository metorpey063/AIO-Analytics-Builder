"""
Load a Service Insights story into a real org: cases in CRM, the rest through custom objects mapped onto the
standard DMOs (see objects.py). Everything goes through the Salesforce CLI session of the config's org alias.

    python3 -m serviceinsights seed demos/{slug} facts       # read-only: the org ids the generator needs
    python3 -m serviceinsights seed demos/{slug} plan        # read-only dry run: generate, check the story, preflight
    python3 -m serviceinsights seed demos/{slug} apply       # metadata -> cases -> service rows -> streams -> mappings -> sync
    python3 -m serviceinsights seed demos/{slug} refresh     # run the data streams again (after apply or reset)
    python3 -m serviceinsights seed demos/{slug} verify      # rows in each DMO, monthly metrics from the live SDM, dashboards
    python3 -m serviceinsights seed demos/{slug} reset       # delete this demo's cases and service rows (keeps the setup)
    python3 -m serviceinsights seed demos/{slug} remove      # reset, then delete the mappings, streams and metadata
    python3 -m serviceinsights seed demos/{slug} flows-restore   # put back Case flows a stopped apply left paused

The demo folder holds service_config.json (org_alias, optional revintel_demo, story settings; see generate.DEFAULTS)
and gets out/ (plan, CSVs) and service_checkpoint.json. Writes happen only in apply / refresh / reset / remove.
Only rows tagged with this demo (Demo_Id__c, Case.Demo_Case_ID__c = svc-{slug}-...) are ever deleted.
"""

import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from org_bootstrap import _sf, _sf_rest  # noqa: E402

from serviceinsights import generate as G, objects as O  # noqa: E402

API = "v64.0"
SDM = "Extended_Service_Insights_SDM_07a"
BYTES_PER_ROW = 2048      # Salesforce counts most records as 2 KB of data storage


class Seed:
    def __init__(self, demo_dir):
        self.dir = os.path.abspath(demo_dir)
        self.slug = os.path.basename(self.dir)
        self.cfg = json.load(open(os.path.join(self.dir, "service_config.json")))
        self.alias = self.cfg["org_alias"]
        self.out = os.path.join(self.dir, "out")
        os.makedirs(self.out, exist_ok=True)
        self.cp_path = os.path.join(self.dir, "service_checkpoint.json")
        self.cp = json.load(open(self.cp_path)) if os.path.exists(self.cp_path) else {"done": [], "streams": {}, "mappings": {}}

    # ── org helpers ─────────────────────────────────────────────────────────
    def save(self):
        json.dump(self.cp, open(self.cp_path, "w"), indent=1)

    def query(self, soql):
        return _sf(["data", "query", "-o", self.alias, "-q", soql]).get("records", [])

    def rest(self, method, path, body=None):
        return _sf_rest(self.alias, method, path, body)

    def sql(self, sql):
        st, body = self.rest("POST", f"/services/data/{API}/ssot/query-sql", {"sql": sql})
        if st >= 300:
            raise RuntimeError(f"query-sql {st}: {str(body)[:300]}")
        return body.get("data", [])

    def bulk(self, op, sobject, rows, ext_id=None):
        if not rows:
            return 0
        cols = sorted({k for r in rows for k in r})
        path = os.path.join(self.out, f"_bulk_{op}_{sobject}.csv")
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        args = ["data", op, "bulk", "-o", self.alias, "--sobject", sobject, "--file", path, "--wait", "30"]
        if ext_id:
            args += ["--external-id", ext_id]
        r = subprocess.run(["sf", *args, "--json"], capture_output=True, text=True, timeout=2400)
        txt = (r.stdout or "") + (r.stderr or "")
        body = {}
        for out in (r.stdout or "", r.stderr or ""):   # the first JSON document, wherever the CLI put it
            if "{" in out:
                try:
                    body = json.JSONDecoder().raw_decode(out, out.find("{"))[0]
                    break
                except json.JSONDecodeError:
                    pass
        if body.get("status") != 0:
            job = (body.get("data") or {}).get("jobId") or next(iter(re.findall(r"750[A-Za-z0-9]{12,15}", txt)), None)
            detail = ""
            if job:
                st, fr = self.rest("GET", f"/services/data/{API}/jobs/ingest/{job}/failedResults/")
                detail = fr if isinstance(fr, str) else json.dumps(fr)
            raise RuntimeError(f"{op} {sobject}: {body.get('message', txt[:300])} Job {job}. Failed rows:\n{detail[:2500]}\nCSV: {path}")
        res = body.get("result", {})
        info = res.get("jobInfo", {})
        failed = int(res.get("numberRecordsFailed") or res.get("failedRecords") or info.get("numberRecordsFailed") or 0)
        done = int(res.get("numberRecordsProcessed") or res.get("processedRecords") or info.get("numberRecordsProcessed") or 0)
        if failed or not done:
            raise RuntimeError(f"{op} {sobject}: {failed} of {len(rows)} failed (job {res.get('jobId') or info.get('id')}). CSV: {path}")
        print(f"  {op} {sobject}: {done}")
        return done

    # ── facts (read-only) ───────────────────────────────────────────────────
    def facts(self):
        c = G.merged(self.cfg)
        names = list(c["agents"])
        users = {u["Name"]: u["Id"] for u in self.query(
            "SELECT Id, Name FROM User WHERE IsActive = true AND Name IN (" + ",".join(f"'{n}'" for n in names) + ")")}
        missing = [n for n in names if n not in users]
        if missing:
            raise SystemExit(f"Agents not found (active users by Name): {missing}. Change `agents` in service_config.json.")
        me = _sf(["org", "display", "-o", self.alias]).get("username")
        presenter = self.query(f"SELECT Id, Name FROM User WHERE Username = '{me}'")[0]
        agents = {n: {"id": users[n], "name": n, **c["agents"][n]} for n in names}
        if presenter["Name"] not in agents:
            agents[presenter["Name"]] = {"id": presenter["Id"], "name": presenter["Name"],
                                         "channels": c["presenter_channels"], "level": 1.0, "presenter": True}
        qnames = {v["queue"] for v in c["channels"].values()} | {c["priority_queue"], c["case_queue"]}
        queues = {}
        for q in self.query("SELECT Id, Name FROM Group WHERE Type = 'Queue' AND Name IN ("
                            + ",".join(f"'{n}'" for n in qnames) + ") ORDER BY CreatedDate"):
            queues.setdefault(q["Name"], q["Id"])
        if qnames - set(queues):
            raise SystemExit(f"Queues not found: {sorted(qnames - set(queues))}. Change the channel queues in service_config.json.")
        case_queues = sorted({r["Queue"]["Name"] for r in self.query(
            "SELECT Queue.Name FROM QueueSobject WHERE SobjectType = 'Case' AND QueueId IN ("
            + ",".join(f"'{i}'" for i in queues.values()) + ")")})
        if c["case_queue"] not in case_queues:
            raise SystemExit(f"Queue {c['case_queue']!r} can't own Cases; set case_queue to one of {case_queues}")
        labels = set(c["presence"].values())
        statuses = {s["MasterLabel"]: s["Id"] for s in self.query("SELECT Id, MasterLabel FROM ServicePresenceStatus")}
        if labels - set(statuses):
            raise SystemExit(f"Presence statuses not found: {sorted(labels - set(statuses))}")
        bh = self.query("SELECT Id FROM BusinessHours WHERE IsDefault = true")[0]["Id"]
        facts = {"slug": self.slug, "agents": agents, "queues": queues, "presence_statuses": statuses,
                 "case_queues": case_queues, "business_hours": bh, "presenter": presenter["Name"]}
        facts.update(self._accounts())
        return facts

    def _accounts(self):
        ri = self.cfg.get("revintel_demo")
        if ri:
            d = os.path.join(ROOT, "demos", ri)
            plan = json.load(open(os.path.join(d, "out", "plan.json")))
            segs = json.load(open(os.path.join(d, "config.json")))["SEGMENTS"] if os.path.exists(os.path.join(d, "config.json")) else {}
            pools = {"culprit": [], "counter": [], "other": []}
            for a in plan["accounts"]:
                m = segs.get(a.get("_seg"), {}).get("mult", 1)
                pools["culprit" if m >= 1.5 else "counter" if m < 0 else "other"].append(a["Id"])
            feat = os.path.join(d, "out", "featured.json")
            featured = json.load(open(feat)).get("account_id") if os.path.exists(feat) else None
            have = {r["Id"] for r in self.query("SELECT Id FROM Account WHERE Demo_External_ID__c != null")}
            pools = {k: [i for i in v if i in have] for k, v in pools.items()}
            return {"accounts": pools, "featured_account": featured, "account_source": f"Rev Intel demo {ri}"}
        n = int(self.cfg.get("accounts", 60))   # 0: cases with no account (e.g. individual members)
        ids = [r["Id"] for r in self.query(f"SELECT Id FROM Account ORDER BY CreatedDate LIMIT {n}")] if n else []
        return {"accounts": {"culprit": [], "counter": [], "other": ids}, "featured_account": None,
                "account_source": f"{len(ids)} accounts in the org" if ids else "no accounts"}

    # ── plan (read-only) ────────────────────────────────────────────────────
    def plan(self, quiet=False):
        from signal_verifier import format_report
        facts = self.facts()
        today = date.today()
        tables, df, rep, seed = G.generate_verified(self.cfg, facts, today)
        json.dump({"today": str(today), "seed": seed, "facts": facts}, open(os.path.join(self.out, "service_plan.json"), "w"), indent=1)
        if quiet:
            return facts, tables, df, rep, seed
        total = sum(len(v) for v in tables.values())
        print(f"Service Insights demo {self.slug} on {self.alias} (dry run, nothing written)")
        print(f"  accounts: {facts['account_source']}; agents: {', '.join(facts['agents'])} (presenter {facts['presenter']})")
        print(f"  {G.merged(self.cfg)['months']} months to {today}, seed {seed}")
        for k, v in tables.items():
            print(f"  {k:18} {len(v):6} rows  -> {'Case (CRM)' if k == 'Case' else O.api(k) + ' -> ' + O.OBJECTS[k]['dmo']}")
        print(f"  total {total} records, ~{total * BYTES_PER_ROW / 1e6:.0f} MB of data storage")
        print("\nStory check (signal_verifier on the case table):")
        print("  " + format_report(rep).replace("\n", "\n  "))
        print("\nWhat the dashboards should show (12 months before the onset -> last 3 whole months):")
        for k, v in G.story_numbers(df, self.cfg, today).items():
            print(f"  {k:32} " + "  ".join(f"{m}: {a}->{b}" for m, (a, b) in v.items()))
        print("\nPreflight:")
        for line in self.preflight(total):
            print("  " + line)
        return facts, tables, df, rep, seed

    def preflight(self, total):
        out = []
        st, lim = self.rest("GET", f"/services/data/{API}/limits")
        if st < 300:
            ds = lim.get("DataStorageMB", {})
            need = total * BYTES_PER_ROW / 1e6
            out.append(f"data storage: {ds.get('Remaining')} of {ds.get('Max')} MB free, this needs ~{need:.0f} MB"
                       + ("  ** NOT ENOUGH **" if ds.get("Remaining", 1e9) < need else ""))
        trig = self.query("SELECT Name FROM ApexTrigger WHERE TableEnumOrId = 'Case' AND Status = 'Active'")
        out.append(f"active Apex triggers on Case: {[t['Name'] for t in trig] or 'none'}")
        try:
            flows = self.query("SELECT ApiName, TriggerType FROM FlowDefinitionView WHERE IsActive = true "
                               "AND TriggerObjectOrEventLabel = 'Case'")
            out.append(f"active flows triggered by Case: {[f['ApiName'] for f in flows] or 'none'}")
        except RuntimeError as e:
            out.append(f"Case flows: couldn't check ({str(e)[:80]})")
        perms = self.query("SELECT PermissionSet.Name FROM PermissionSetAssignment WHERE Assignee.Username = '"
                           + _sf(["org", "display", "-o", self.alias]).get("username") + "' AND PermissionSet.PermissionsCreateAuditFields = true")
        out.append("Set Audit Fields (back-dated CreatedDate): " + ("yes" if perms else "** NO: assign a permission set with it **"))
        have = self.query("SELECT QualifiedApiName FROM EntityDefinition WHERE QualifiedApiName LIKE 'AIO_Svc_%'")
        out.append(f"AIO service objects already in the org: {len(have)} of {len(O.OBJECTS)}")
        if have or self.query("SELECT QualifiedApiName FROM FieldDefinition WHERE EntityDefinition.QualifiedApiName = 'Case' "
                              f"AND QualifiedApiName = '{O.CASE_EXT_ID}'"):
            n = self.query(f"SELECT COUNT(Id) n FROM Case WHERE {O.CASE_EXT_ID} LIKE 'svc-{self.slug}-%'")
            out.append(f"this demo's cases already loaded: {n[0]['n'] if n else 0}")
        out.append(f"done steps in the checkpoint: {self.cp['done'] or 'none'}")
        return out

    # ── apply ───────────────────────────────────────────────────────────────
    def step(self, name, fn):
        if name in self.cp["done"]:
            print(f"= {name} (done)")
            return
        print(f"> {name}")
        fn()
        self.cp["done"].append(name)
        self.save()

    def apply(self):
        facts, tables, df, rep, seed = self.plan(quiet=True)
        if not rep["ok"]:
            raise SystemExit("The story check failed on every draw; run `plan` to see why. Nothing written.")
        self.cp["seed"], self.cp["build_date"] = seed, str(date.today())
        self.save()
        self.step("metadata", self._metadata)
        self.step("permission set", self._assign)
        if "cases" not in self.cp["done"] and self.cfg.get("pause_case_flows", True):
            self.pause_flows()
            try:
                self.step("cases", lambda: self._cases(tables["Case"]))
            finally:
                self.restore_flows()
        self.step("cases", lambda: self._cases(tables["Case"]))
        self.step("service rows", lambda: self._children(tables))
        self._links()   # every apply: links only rows still holding keys (a step would be skipped after a reset)
        self.step("streams", self._streams)
        self.step("mappings", self._mappings)
        self.refresh()
        print("\nApplied. The streams sync in the background (first runs took ~5 min on AIO Dev); "
              f"then run `verify`.")

    def _metadata(self):
        d = tempfile.mkdtemp(prefix="aio_svc_")
        try:
            json.dump({"packageDirectories": [{"path": "force-app", "default": True}], "sourceApiVersion": "64.0"},
                      open(os.path.join(d, "sfdx-project.json"), "w"))
            for rel, xml in O.metadata_files().items():
                p = os.path.join(d, "force-app", "main", "default", rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                open(p, "w").write(xml)
            _sf(["project", "deploy", "start", "-o", self.alias, "-d", "force-app", "--wait", "20"], cwd=d, timeout=1500)
            print(f"  deployed {len(O.OBJECTS)} objects, Case.{O.CASE_EXT_ID}, permission set {O.PERMSET}")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def _assign(self):
        me = _sf(["org", "display", "-o", self.alias]).get("username")
        if self.query(f"SELECT Id FROM PermissionSetAssignment WHERE PermissionSet.Name = '{O.PERMSET}' "
                      f"AND Assignee.Username = '{me}'"):
            print(f"  {O.PERMSET} already assigned")
            return
        try:
            _sf(["org", "assign", "permset", "-n", O.PERMSET, "-o", self.alias])
        except RuntimeError as e:
            if "duplicate" not in str(e).lower():
                raise
        print(f"  {O.PERMSET} assigned to the running user")

    # ── Case automation: paused while the cases load ────────────────────────
    # In SDO orgs the Case flows reassign owners, clear IsEscalated, add entitlements + milestones and start
    # live Omni routing on every inserted case (probe, 2026-12-03), so they're off for the load and the exact
    # active versions are put back afterwards. The versions are in the checkpoint until restored.
    def _case_flows(self):
        names = [f["ApiName"] for f in self.query("SELECT ApiName FROM FlowDefinitionView WHERE IsActive = true "
                                                   "AND TriggerObjectOrEventLabel = 'Case'")]
        if not names:
            return []
        return _sf(["data", "query", "-o", self.alias, "--use-tooling-api", "-q",
                    "SELECT Id, DeveloperName, ActiveVersion.VersionNumber FROM FlowDefinition WHERE DeveloperName IN ("
                    + ",".join(f"'{n}'" for n in names) + ")"]).get("records", [])

    def _set_flow(self, fid, version):
        st, body = self.rest("PATCH", f"/services/data/{API}/tooling/sobjects/FlowDefinition/{fid}",
                             {"Metadata": {"activeVersionNumber": version}})
        if st >= 300:
            raise RuntimeError(f"FlowDefinition {fid} -> version {version}: {st} {str(body)[:200]}")

    def pause_flows(self):
        paused = self.cp.setdefault("paused_flows", {})
        for f in self._case_flows():
            paused[f["DeveloperName"]] = {"id": f["Id"], "version": f["ActiveVersion"]["VersionNumber"]}
            self.save()   # saved before the change, so a crash can always restore it
            self._set_flow(f["Id"], 0)
            print(f"  paused flow {f['DeveloperName']} (version {f['ActiveVersion']['VersionNumber']})")

    def restore_flows(self):
        paused = self.cp.get("paused_flows", {})
        for name, f in list(paused.items()):
            self._set_flow(f["id"], f["version"])
            paused.pop(name)
            self.save()
            print(f"  restored flow {name} (version {f['version']})")

    def _case_ids(self):
        rows = self.query(f"SELECT Id, {O.CASE_EXT_ID} FROM Case WHERE {O.CASE_EXT_ID} LIKE 'svc-{self.slug}-%'")
        return {r[O.CASE_EXT_ID]: r["Id"] for r in rows}

    def _cases(self, cases):
        have = self._case_ids()
        todo = [r for r in cases if r[O.CASE_EXT_ID] not in have]
        print(f"  {len(have)} already loaded, {len(todo)} to insert")
        for i in range(0, len(todo), 2000):
            self.bulk("upsert", "Case", todo[i:i + 2000], ext_id=O.CASE_EXT_ID)

    def _children(self, tables):
        ids = self._case_ids()
        for obj in O.ORDER:
            rows = []
            for r in tables[obj]:
                r = dict(r)
                for f in ("Related_To_Id__c", "Case_Id__c", "Subject_Id__c"):
                    if f in r:
                        r[f] = ids[r[f]]
                rows.append(r)
            have = {x["Key__c"] for x in self.query(f"SELECT Key__c FROM {O.api(obj)} WHERE Demo_Id__c = '{self.slug}'")}
            todo = [r for r in rows if r["Key__c"] not in have]
            self.bulk("upsert", O.api(obj), todo, ext_id="Key__c")

    def _links(self):
        """Point the survey links at record Ids (the DMO ids) instead of the keys the rows were generated with."""
        ids = {}
        for obj in {t for links in O.LINKS.values() for t in links.values()}:
            ids.update({r["Key__c"]: r["Id"] for r in self.query(
                f"SELECT Id, Key__c FROM {O.api(obj)} WHERE Demo_Id__c = '{self.slug}'")})
        for obj, links in O.LINKS.items():
            rows = self.query(f"SELECT Id, {', '.join(links)} FROM {O.api(obj)} WHERE Demo_Id__c = '{self.slug}'")
            todo = []
            for r in rows:
                upd = {f: ids[r[f]] for f in links if r.get(f) in ids}
                if upd:
                    todo.append({"Id": r["Id"], **upd})
            self.bulk("update", O.api(obj), todo)

    def _streams(self):
        for obj in O.OBJECTS:
            name = O.stream_name(obj)
            st, body = self.rest("GET", f"/services/data/v62.0/ssot/data-streams/{name}")
            if st >= 300:
                st, body = self.rest("POST", "/services/data/v62.0/ssot/data-streams", O.stream_payload(obj))
                if st >= 300:
                    raise RuntimeError(f"stream {name}: {st} {str(body)[:300]}")
                body = body[0] if isinstance(body, list) else body
            self.cp["streams"][obj] = {"stream": body["name"], "dlo": body["dataLakeObjectInfo"]["name"]}
            self.save()
            print(f"  stream {body['name']}")
        for obj, s in self.cp["streams"].items():
            for _ in range(60):
                st, body = self.rest("GET", f"/services/data/v62.0/ssot/data-streams/{s['stream']}")
                if (body or {}).get("dataLakeObjectInfo", {}).get("status") == "ACTIVE":
                    break
                time.sleep(10)
            else:
                raise RuntimeError(f"{s['stream']} never reached ACTIVE")

    def _mappings(self):
        for obj, s in self.cp["streams"].items():
            dmo = O.OBJECTS[obj]["dmo"]
            st, body = self.rest("GET", f"/services/data/{API}/ssot/data-model-object-mappings?dataspace=default&dmoDeveloperName={dmo}")
            mine = [m for m in (body or {}).get("objectSourceTargetMaps", []) if m["sourceEntityDeveloperName"] == s["dlo"]]
            if mine:
                self.cp["mappings"][obj] = mine[0]["developerName"]
            else:
                st, body = self.rest("POST", f"/services/data/{API}/ssot/data-model-object-mappings?dataspace=default",
                                     O.mapping_payload(obj, s["dlo"]))
                if st >= 300:
                    raise RuntimeError(f"mapping {obj} -> {dmo}: {st} {str(body)[:300]}")
                self.cp["mappings"][obj] = body["developerName"]
            self.save()
            print(f"  {s['dlo']} -> {dmo}")

    def refresh(self):
        names = [s["stream"] for s in self.cp["streams"].values()] + ["Case_Home"]
        for n in names:
            st, body = self.rest("POST", f"/services/data/v62.0/ssot/data-streams/{n}/actions/run", {})
            print(f"  sync {n}: {'started' if st < 300 else f'{st} {str(body)[:160]}'}")

    # ── verify (read-only) ──────────────────────────────────────────────────
    def verify(self):
        expected = {}
        plan = os.path.join(self.out, "service_plan.json")
        if os.path.exists(plan):
            p = json.load(open(plan))
            tables, _ = G.generate({**self.cfg, "seed": p["seed"]}, p["facts"], date.fromisoformat(p["today"]))
            expected = {k: len(v) for k, v in tables.items()}
        rows = {r["Name"]: r for r in self.query(
            "SELECT Name, ImportRunStatus, LastRefreshDate, TotalNumberOfRowsAdded FROM DataStream WHERE Name LIKE 'AIO_Svc_%' OR Name = 'Case_Home'")}
        print("Streams:")
        for n, r in sorted(rows.items()):
            print(f"  {n:34} {r['ImportRunStatus']:10} last {r['LastRefreshDate']}  rows {r['TotalNumberOfRowsAdded']}")
        print("Rows in each DMO from this demo's objects (expected):")
        for obj in O.OBJECTS:
            dmo = O.OBJECTS[obj]["dmo"]
            n = self.sql(f'SELECT COUNT(*) FROM "{dmo}" WHERE "ssot__DataSourceObjectId__c" = \'{O.api(obj)}\'')[0][0]
            print(f"  {dmo:36} {n:6}  ({expected.get(obj, '?')})")
        n = self.query(f"SELECT COUNT(Id) n FROM Case WHERE {O.CASE_EXT_ID} LIKE 'svc-{self.slug}-%'")[0]["n"]
        dmo_cases = self.sql('SELECT COUNT(*) FROM "ssot__Case__dlm"')[0][0]
        print(f"  Case: {n} demo cases in CRM ({expected.get('Case', '?')}), {dmo_cases} cases in ssot__Case__dlm")
        print(f"Monthly metrics from {SDM} (last 6 months):")
        for m in ("Average_CSAT_SI_mtc", "Escalated_Cases_Extended_V2_SI_mtc", "Avg_Wait_Time_hrs_SI_mtc",
                  "Avg_Handle_Time_Minutes_SI_mtc", "Percent_First_Contact_Resolution_Extended_V2_SI_mtc", "Omni_Utilization_SI_mtc"):
            st, body = self.rest("POST", "/services/data/v65.0/semantic-engine/gateway",
                                 {"semanticModelApiName": SDM, "dataspace": "default",
                                  "structuredMetricQuery": {"model_api_name": SDM, "time_grain": "Month",
                                                            "submetric_definition": {"metric_api_name": m}}})
            vals = (body or {}).get("queryResults", {}).get("queryData", {}).get("rows", []) if st < 300 else []
            this_month = date.today().strftime("%Y-%m")   # metrics on the date dimension list months out to 2027
            shown = [(str(r["values"][0])[:7], round(r["values"][1], 3) if isinstance(r["values"][1], float) else r["values"][1])
                     for r in vals if r["values"][0] and str(r["values"][0])[:7] < this_month][-6:]
            print(f"  {m:46} {shown if shown else f'NO DATA {st} {str(body)[:120]}'}")
        print("Dashboards:")
        st, body = self.rest("GET", "/services/data/v66.0/tableau/workspaces/Service_Insights/assets?pageSize=200")
        for a in (body or {}).get("workspaceAssets", []):
            if a["assetType"] != "AnalyticsDashboard":
                continue
            st, d = self.rest("GET", f"/services/data/v67.0/tableau/dashboards/{a['assetId']}?minorVersion=14")
            ws = (d or {}).get("widgets", {})
            bad = [w["name"] for w in ws.values() if w.get("status") not in (None, "Ok")]
            print(f"  {a['label']:24} {len(ws)} widgets, {len(bad)} not Ok {bad[:5]}")

    # ── reset / remove ──────────────────────────────────────────────────────
    def reset(self):
        for obj in reversed(O.ORDER):
            try:
                rows = self.query(f"SELECT Id FROM {O.api(obj)} WHERE Demo_Id__c = '{self.slug}'")
            except RuntimeError:
                continue   # object not deployed
            self.bulk("delete", O.api(obj), [{"Id": r["Id"]} for r in rows])
        ids = list(self._case_ids().values())
        self.bulk("delete", "Case", [{"Id": i} for i in ids])
        self.cp["done"] = [d for d in self.cp["done"] if d not in ("cases", "service rows", "survey links")]
        self.save()
        print("Deleted this demo's rows. Run `refresh` so Data Cloud drops them.")

    def remove(self):
        self.reset()
        for obj, dev in list(self.cp["mappings"].items()):
            st, _ = self.rest("DELETE", f"/services/data/{API}/ssot/data-model-object-mappings/{dev}?dataspace=default")
            print(f"  mapping {dev}: {st}")
            self.cp["mappings"].pop(obj)
            self.save()
        for obj, s in list(self.cp["streams"].items()):
            st, _ = self.rest("DELETE", f"/services/data/v62.0/ssot/data-streams/{s['stream']}?shouldDeleteDataLakeObject=true")
            print(f"  stream {s['stream']}: {st}")
            self.cp["streams"].pop(obj)
            self.save()
        others = self.query(f"SELECT COUNT(Id) n FROM Case WHERE {O.CASE_EXT_ID} != null")[0]["n"]
        if others:
            print(f"Keeping the metadata: {others} cases from other service demos still use {O.CASE_EXT_ID}.")
            return
        d = tempfile.mkdtemp(prefix="aio_svc_rm_")
        try:
            members = O.destructive_members()
            types = "".join(f"<types>{''.join(f'<members>{m}</members>' for m in ms)}<name>{t}</name></types>" for t, ms in members.items())
            open(os.path.join(d, "package.xml"), "w").write(
                '<?xml version="1.0" encoding="UTF-8"?><Package xmlns="http://soap.sforce.com/2006/04/metadata"><version>64.0</version></Package>')
            open(os.path.join(d, "destructiveChanges.xml"), "w").write(
                f'<?xml version="1.0" encoding="UTF-8"?><Package xmlns="http://soap.sforce.com/2006/04/metadata">{types}<version>64.0</version></Package>')
            for a in self.query(f"SELECT Id FROM PermissionSetAssignment WHERE PermissionSet.Name = '{O.PERMSET}'"):
                _sf(["data", "delete", "record", "-s", "PermissionSetAssignment", "-i", a["Id"], "-o", self.alias])
            subprocess.run(["sf", "project", "deploy", "start", "--metadata-dir", d, "-o", self.alias, "--wait", "20"],
                           capture_output=True, text=True, timeout=1500)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        left = self.query("SELECT QualifiedApiName FROM EntityDefinition WHERE QualifiedApiName LIKE 'AIO_Svc_%'")
        print("Metadata removed." if not left else f"Still in the org: {[x['QualifiedApiName'] for x in left]}")
        self.cp["done"] = []
        self.save()


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    s = Seed(argv[0])
    cmd = argv[1]
    if cmd == "facts":
        print(json.dumps(s.facts(), indent=1))
    elif cmd in ("plan", "apply", "refresh", "verify", "reset", "remove"):
        getattr(s, cmd)()
    elif cmd == "flows-restore":
        s.restore_flows()
    else:
        sys.exit(f"Unknown command {cmd!r}.\n{__doc__}")
