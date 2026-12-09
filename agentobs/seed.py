"""
Load synthetic Agentforce sessions into the SDO Agentforce Observability QBrix objects, so Agentforce Studio's
Analytics and Optimization dashboards show a deliberate story for one deployed agent.

    python3 -m agentobs demos/{slug} facts      # read-only: planner id, users, Quality_Score tags, Bot row
    python3 -m agentobs demos/{slug} plan       # read-only dry run: row counts and the quality story
    python3 -m agentobs demos/{slug} apply      # insert the rows (tagged Demo_Identifier__c = demo_tag), then sync
    python3 -m agentobs demos/{slug} refresh    # run the QBrix data streams
    python3 -m agentobs demos/{slug} redate     # the day before a demo: re-time the rows to today, then sync
    python3 -m agentobs demos/{slug} full-refresh   # Full Refresh every QBrix stream through the Data Cloud UI (drops deleted rows)
    python3 -m agentobs demos/{slug} verify     # rows in the STDM DMOs for this agent, and the Bot row
    python3 -m agentobs demos/{slug} reset      # delete this demo's rows only (Demo_Identifier__c)

The demo folder holds obs_config.json (org_alias, agent_api, demo_tag, archetypes; see generate.py).
Requirements: the QBrix installed, and the agent deployed + activated (its Bot row gates Optimization).
"""

import json
import os
import sys
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from org_bootstrap import _sf  # noqa: E402
from serviceinsights.seed import Seed  # noqa: E402  (shared org helpers: bulk, query, sql, rest, checkpoint)

from agentobs import generate as G  # noqa: E402

QBRIX_PREFIX = "SDO_Analytics_"   # the SDO Observability QBrix; AIO's own copies (agentanalytics) use "AIO_"
SUFFIX = dict(
    td="AIAgentTagDefinition_v2", tda="AIAgentTagDefinitionAss_v2", tag="AIAgentTag_v2", sess="AIAgentSession_v2",
    part="AIAgentSessionParticipa_v2", inter="AiAgentInteraction_v2", msg="AIAgentInteractionMessa_v2",
    step="AIAgentInteractionStep_v2", mom="AIAgentMoment_v2", mi="AIAgentMomentInteractio_v2", ta="AIAgentTagAssociation_v2")


def objects(prefix=QBRIX_PREFIX):
    """{key: object API name} for one set of observability objects."""
    return {k: f"{prefix}{v}__c" for k, v in SUFFIX.items()}


OBJ = objects()
ORDER = list(OBJ)                      # parents first; delete in reverse
QUALITY_DEF = "Quality_Score"


class ObsSeed(Seed):
    def __init__(self, demo_dir):        # same helpers as the Service Insights seeder, its own config + checkpoint
        self.dir = os.path.abspath(demo_dir)
        self.slug = os.path.basename(self.dir)
        self.cfg = json.load(open(os.path.join(self.dir, "obs_config.json")))
        self.alias = self.cfg["org_alias"]
        self.out = os.path.join(self.dir, "out")
        os.makedirs(self.out, exist_ok=True)
        self.cp_path = os.path.join(self.dir, "obs_checkpoint.json")
        self.cp = json.load(open(self.cp_path)) if os.path.exists(self.cp_path) else {"done": []}
        self.prefix = self.cfg.get("object_prefix", QBRIX_PREFIX)   # obs_config "object_prefix": "AIO_" on AIO-deployed orgs
        self.obj = objects(self.prefix)

    @property
    def stream_prefix(self):
        """Every observability object (and its CRM stream) starts {prefix}AI / {prefix}Ai; other AIO_ streams don't."""
        return self.prefix + "AI"

    # ── read-only ───────────────────────────────────────────────────────────
    def facts(self):
        c, agent = self.cfg, self.cfg["agent_api"]
        planners = self.query(f"SELECT Id, DeveloperName FROM GenAiPlannerDefinition WHERE DeveloperName LIKE '{agent}_v%' "
                              "ORDER BY DeveloperName DESC")
        if not planners:
            raise SystemExit(f"No planner for {agent}: deploy and activate the agent first (Agent Script bundle, then `sf agent activate`).")
        qdef = self.query(f"SELECT Id, External_ID__c FROM {self.obj['td']} WHERE Developer_Name__c = '{QUALITY_DEF}' LIMIT 1")
        if not qdef:
            raise SystemExit("No Quality_Score tag definition in the QBrix objects; is the Observability QBrix installed?")
        qkey = qdef[0]["External_ID__c"]
        # a tag's definition link holds the External ID key, or (agentanalytics relinks) the definition's record Id
        qtags = {r["Value__c"]: r["External_ID__c"] for r in self.query(
            f"SELECT Value__c, External_ID__c FROM {self.obj['tag']} WHERE AI_Agent_Tag_Definition_Id__c IN ('{qkey}', '{qdef[0]['Id']}')")}
        if set(qtags) < {"1", "2", "3", "4", "5"}:
            raise SystemExit(f"Quality_Score tags 1-5 missing (found {sorted(qtags)})")
        users = [r["Id"] for r in self.query("SELECT Id FROM User WHERE IsActive = true AND UserType = 'Standard' ORDER BY CreatedDate LIMIT 40")]
        me = _sf(["org", "display", "-o", self.alias]).get("username")
        owner = self.query(f"SELECT Id FROM User WHERE Username = '{me}'")[0]["Id"]
        return {"planner_id": planners[0]["Id"], "agent_version": planners[0]["DeveloperName"], "user_ids": users,
                "session_owner": owner, "quality_def": qkey, "quality_tags": qtags}

    def plan(self, quiet=False):
        facts = self.facts()
        today = date.today()
        summaries, tables = G.generate(self.cfg, facts, today)
        json.dump({"today": str(today), "facts": facts}, open(os.path.join(self.out, "obs_plan.json"), "w"), indent=1)
        if quiet:
            return facts, summaries, tables
        st = G.story(summaries, self.cfg)
        print(f"Agentforce observability demo {self.slug} for {self.cfg['agent_api']} on {self.alias} (dry run, nothing written)")
        for k, rows in tables.items():
            print(f"  {self.obj[k]:46} {len(rows):6} rows")
        print(f"  total {sum(len(v) for v in tables.values())} rows, demo tag {self.cfg['demo_tag']}")
        print(f"\nStory: {st['sessions']} sessions over {self.cfg.get('days', 90)} days, {st['escalation_rate']:.0%} escalated; "
              f"average quality {st['quality_first_30_days']} (first 30 days) -> {st['quality_last_30_days']} (last 30)")
        print("  quality by subagent: " + ", ".join(f"{t} {a}" for t, a, _ in st["by_topic"]))
        print("  lowest intents:      " + ", ".join(f"{i} {a}" for i, a, _ in st["by_intent"][:5]))
        print("\nPreflight:")
        bot = self.sql(f'SELECT COUNT(*) FROM "ssot__Bot__dlm" WHERE "ssot__DeveloperName__c" = \'{self.cfg["agent_api"]}\'')[0][0]
        print(f"  Bot row for {self.cfg['agent_api']} (gates Optimization): {'yes' if bot else '** missing: activate the agent and sync BotDefinition_Home **'}")
        have = self.query(f"SELECT COUNT(Id) n FROM {self.obj['sess']} WHERE Demo_Identifier__c = '{self.cfg['demo_tag']}'")[0]["n"]
        print(f"  this demo's sessions already loaded: {have}")
        return facts, summaries, tables

    # ── writes ──────────────────────────────────────────────────────────────
    def apply(self):
        facts, summaries, tables = self.plan(quiet=True)
        tag = self.cfg["demo_tag"]
        for k in ORDER:
            have = {r["External_ID__c"] for r in self.query(f"SELECT External_ID__c FROM {self.obj[k]} WHERE Demo_Identifier__c = '{tag}'")}
            todo = [r for r in tables[k] if r["External_ID__c"] not in have]
            print(f"  {self.obj[k]}: {len(have)} loaded, {len(todo)} to insert")
            for i in range(0, len(todo), 5000):
                self.bulk("import", self.obj[k], todo[i:i + 5000])
        self.cp["applied"] = str(date.today())
        self.save()
        self.refresh()
        print("\nLoaded. The QBrix streams sync in the background (a few minutes); then run `verify`.")

    def streams(self):
        st, body = self.rest("GET", "/services/data/v62.0/ssot/data-streams?limit=200")
        return [s["name"] for s in (body or {}).get("dataStreams", []) if s["name"].lower().startswith(self.stream_prefix.lower())]

    def refresh(self):
        for n in self.streams():
            st, body = self.rest("POST", f"/services/data/v62.0/ssot/data-streams/{n}/actions/run", {})
            print(f"  sync {n}: {'started' if st < 300 else f'{st} {str(body)[:120]}'}")

    def full_refresh(self):
        """Full Refresh each of the observability objects' streams from the Data Cloud UI. An API-started run is incremental (it never
        drops deleted rows) and ignores refreshMode; the full refresh only runs from an interactive session. This opens
        one in Playwright's bundled Chromium (managed Chrome can block remote debugging) through a CLI login URL.
        A new full refresh cancels one already running (which then reads FAILURE), so busy streams are skipped."""
        import subprocess
        import deps
        if not deps.browser_ready().get("ok"):
            raise SystemExit("Playwright's Chromium isn't installed (python3 deps.py).")
        from playwright.sync_api import sync_playwright
        rows = self.query(f"SELECT Id, Name, ImportRunStatus FROM DataStream WHERE Name LIKE '{self.stream_prefix}%' ORDER BY Name")
        app = self.query("SELECT DurableId FROM AppDefinition WHERE DeveloperName = 'Audience360'")   # the Data Cloud app
        if not app:
            raise SystemExit("Data Cloud app (Audience360) not found")
        r = subprocess.run(["sf", "org", "open", "-o", self.alias, "--url-only", "--path", f"/lightning/app/{app[0]['DurableId']}", "--json"],
                           capture_output=True, text=True)
        url = json.loads(r.stdout[r.stdout.find("{"):])["result"]["url"]
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            pg = b.new_page(viewport={"width": 1500, "height": 950})
            pg.goto(url, wait_until="domcontentloaded")
            pg.wait_for_timeout(8000)
            base = pg.url.split("/lightning/")[0]
            for row in rows:
                if row["ImportRunStatus"] in ("PENDING", "IN_PROGRESS", "PROCESSING"):
                    print(f"  {row['Name']:44} skipped: a refresh is already {row['ImportRunStatus'].lower()}")
                    continue
                try:
                    pg.goto(f"{base}/lightning/r/DataStream/{row['Id']}/view", wait_until="domcontentloaded")
                    pg.wait_for_timeout(14000)
                    pg.get_by_role("button", name="Refresh Now").first.click(timeout=15000)
                    pg.wait_for_timeout(2500)
                    dlg = pg.locator("[role=dialog]").filter(has_text="Select the update type")
                    dlg.get_by_text("Full Refresh", exact=True).click(timeout=8000)
                    pg.wait_for_timeout(800)
                    dlg.get_by_role("button", name="Refresh Now").click(timeout=8000)
                    pg.wait_for_timeout(4000)
                    print(f"  {row['Name']:44} full refresh queued")
                except Exception as e:
                    print(f"  {row['Name']:44} FAILED: {str(e)[:120]}")
            b.close()
        print("Full refreshes take a few minutes; then run `verify`.")

    def redate(self):
        """The *_Timestamp__c formulas add TODAY to Start_Days, but End_Timestamp__c is a stored value written at
        load time: days later, sessions would end before they start and Agentforce Studio hides them. Rewrite the
        end times from the same day offsets, and touch every row so the next sync re-reads them all."""
        plan = json.load(open(os.path.join(self.out, "obs_plan.json")))
        loaded = date.fromisoformat(self.cp.get("applied") or plan["today"])
        _, tables = G.generate(self.cfg, plan["facts"], loaded)   # the load day's rows: same keys, same offsets
        shift = date.today() - loaded
        from datetime import datetime
        moved = lambda v: (datetime.strptime(v, "%Y-%m-%dT%H:%M:%S.000Z") + shift).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        want = {r["External_ID__c"]: moved(r["End_Timestamp__c"]) for k in ("sess", "part") for r in tables[k]}
        tag = self.cfg["demo_tag"]
        for k in ORDER:
            rows = self.query(f"SELECT Id, External_ID__c FROM {self.obj[k]} WHERE Demo_Identifier__c = '{tag}'")
            upd = [{"Id": r["Id"], "End_Timestamp__c": want[r["External_ID__c"]]} if k in ("sess", "part") and r["External_ID__c"] in want
                   else {"Id": r["Id"], "Demo_Identifier__c": tag} for r in rows]
            for i in range(0, len(upd), 5000):
                self.bulk("update", self.obj[k], upd[i:i + 5000])
        self.cp["redated"] = str(date.today())
        self.save()
        self.refresh()

    def reset(self):
        tag = self.cfg["demo_tag"]
        for k in reversed(ORDER):
            rows = self.query(f"SELECT Id FROM {self.obj[k]} WHERE Demo_Identifier__c = '{tag}'")
            self.bulk("delete", self.obj[k], [{"Id": r["Id"]} for r in rows])
        self.cp.pop("applied", None)
        self.save()
        print("Deleted this demo's rows. Run `refresh` so Data Cloud drops them.")

    def verify(self):
        agent = self.cfg["agent_api"]
        rows = {r["Name"]: r for r in self.query(
            f"SELECT Name, ImportRunStatus, LastRefreshDate, TotalNumberOfRowsAdded FROM DataStream WHERE Name LIKE '{self.stream_prefix}%'")}
        print("Observability streams:")
        for n, r in sorted(rows.items()):
            print(f"  {n:44} {r['ImportRunStatus']:9} last {r['LastRefreshDate']}  rows {r['TotalNumberOfRowsAdded']}")
        q = lambda s: self.sql(s)
        sess = q(f'SELECT COUNT(DISTINCT "ssot__AiAgentSessionId__c") FROM "ssot__AiAgentSessionParticipant__dlm" WHERE "ssot__AiAgentApiName__c" = \'{agent}\'')
        print(f"Sessions in the STDM for {agent}: {sess[0][0]}")
        span = q('SELECT MIN(s."ssot__StartTimestamp__c"), MAX(s."ssot__StartTimestamp__c") FROM "ssot__AiAgentSession__dlm" s '
                 f'JOIN "ssot__AiAgentSessionParticipant__dlm" p ON p."ssot__AiAgentSessionId__c" = s."ssot__Id__c" WHERE p."ssot__AiAgentApiName__c" = \'{agent}\'')
        print(f"  dated {span[0][0]} -> {span[0][1]}")
        bot = q(f'SELECT COUNT(*) FROM "ssot__Bot__dlm" WHERE "ssot__DeveloperName__c" = \'{agent}\'')[0][0]
        print(f"Bot row (Optimization gate): {'yes' if bot else 'missing'}")


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    s = ObsSeed(argv[0])
    cmd = argv[1]
    if cmd == "facts":
        print(json.dumps(s.facts(), indent=1))
    elif cmd in ("plan", "apply", "refresh", "redate", "verify", "reset"):
        getattr(s, cmd)()
    elif cmd == "full-refresh":
        s.full_refresh()
    else:
        sys.exit(f"Unknown command {cmd!r}.\n{__doc__}")
