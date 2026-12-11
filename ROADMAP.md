# AIO Analytics Builder — Roadmap

Planned enhancements, fixes, and integration work. Updated as items are completed or re-prioritized.

## Top Priorities

The Web UI home page shows this list (title, status, summary) with live vote counts. Keep it to 5 items, one line each, in the form `1. **Title** | Status | Summary`. After editing, run `python3 roadmap_votes.py sync` to push it to the roadmap org (items that drop off keep their votes).

1. **Sales Insights customizations** | Next | Tailor the deployed Sales Insights data and dashboards to a customer through a config file
2. **Data apps from a description** | In progress | Describe the app a customer needs; AIO designs the data model, generates the mock data and builds the data app on it
3. **Service Insights deployment** | Planned | Deploy the Service Insights dashboard package to any org with Data Cloud, like Sales Insights
4. **Tableau Studio skills in the Web UI** | Planned | Generate and install a demo's Studio skills from the Web UI and at the end of a build
5. **Agentforce action trigger for close-loop** | Planned | Create the story's follow-ups from an Agentforce action instead of a Slack button

## Planned

### Data apps from a description
- The Data Apps pages build on existing data only. Add a third source, "Describe it": the SE writes what the customer wants (e.g. Coeur Mining tracking haul trucks, loaders and parking spots by mineral at one site, to optimize parking), and AIO designs a fit-for-purpose data model (not the metric-by-dimension demo shape), generates realistic mock data with the problem engineered in, loads it (Data Cloud + SDM for Next, a published .hyper for Cloud) and builds the data app on it

### Richer demo data (named entities, volume and money)
- Seen on the Virgin Voyages data apps (2026-12-07): the normal build data tells the story, but the apps stop at a 4-row region table. Three additions to `data_generator`, keeping one row per entity per period so Pulse, Next and `signal_verifier` are unchanged:
  - **Named entities**: the entity gets a noun from the story (sailing, account, clinic), a realistic name and fixed attributes (owner, start date). Entity IDs today are `E-0001…`, one per dimension combination. Gives the apps and Concierge a "which sailings need attention" list
  - **A volume and a money measure** next to the rates (guests served, onboard revenue), so the story can say how many and how much (the walkthrough's financial impact step too), and Pulse gets a Year to Date sum metric
  - **Every dimension designed**: each dimension gets at least mild variation (VV's Ship had none, so the Cloud app spent a chart on four ships at 73–76%)

### Sales Insights customizations
- `/deploy-sales-insights` deploys 6 dashboards with fixed, generic, seeded data (`salesinsights/DESIGN.md`). Next: a customer config (company, products, regions, team, story) that drives the generated data and dashboard labels

### Service Insights deployment
- The Service Insights counterpart of `/deploy-sales-insights`: capture the package from the source org, generate synthetic service data, deploy to any org with Data Cloud. Reuse `salesinsights/` (capture → generate → deploy)

### Agent Analytics (`/deploy-agent-analytics`) — coming soon
- Goal: on any org with Data Cloud and Agentforce, fill Agentforce Studio's Observe → Analytics and Optimization views with a deliberate story for one agent (what's going wrong, in which subagent and intent, and the escalations it causes), without the SDO Observability QBrix. Homepage card in In the Works. Engine: `agentobs/` (built for the CFA GCC demo on QBrix orgs) plus a new deploy layer
- How the data gets in (seen on the Tab Next & Slack org, 2026-12-05): each standard agent DMO (`ssot__AIAgentSession__dlm`, Interaction, Message, Step, Moment, Tag, Tag Definition, …) has two sources, the platform's own session-tracing DLO (`AiAgentSession__dll`) and the QBrix custom-object stream (`SDO_Analytics_AIAgentSession_v2_c_Home__dll`, 18–21 mapped fields). AIO adds its own custom-object source the same way, next to the platform's
- Phase 0, spike on AIO Dev (read-only first): what the org needs (Agentforce, session tracing on so the DMOs exist, Data Cloud), which DMOs and fields Analytics and Optimization read, whether a second source on an STDM DMO shows up in the views, and whether Optimization needs the Data Q&A index. Go/no-go and a preflight list come out of it
- Phase 1, capture (read-only, Tab Next & Slack org): the 11 QBrix objects (fields, the `*_Timestamp__c` formulas), each stream's field list and category, and the DMO field mappings → `agentanalytics/package/`. Use AIO names (`AIO_Agent*__c`) so it never collides with an installed QBrix
- Phase 2, deploy: preflight; deploy the objects + a field-access permission set; create the CRM streams (`Id` as key, category matching each DMO); create the mappings (`fieldMapping`, with the key field); seed the tag definitions (Quality_Score and its values). On an org that already has the QBrix, skip this and load into the QBrix objects, as `agentobs` does today
- Phase 3, the agent: use an active agent the SE names, or deploy a minimal one from an Agent Script bundle (as in `demos/cfa_observability/agent/`), then sync `BotDefinition_Home` so Optimization can join sessions to it
- Phase 4, the story: the SE describes the agent (purpose, subagents, the problem); Claude drafts the `agentobs` archetypes (intents, quality ranges, weights, escalation, sample turns), checked so the named subagent and intent come out worst and the trend moves the right way
- Phase 5, load and keep it fresh: `agentobs` apply → sync → `redate` + Full Refresh (through the UI driver) before a demo → verify (DMO counts, the Bot row, a picture of Analytics and Optimization)
- Phase 6, the product: skill, a Web UI page that replaces the Coming soon card (describe → plan → deploy → refresh → verify → remove), a talk track section, and `remove` that deletes only what it created (rows by demo tag, then streams, mappings and objects)
- Risks: Full Refresh only runs from the UI; orgs without Agentforce or session tracing can't show the views at all; the platform's own rows sit alongside the synthetic ones

### Tableau Studio skills (/studio) — Web UI and build flow
- Currently CLI only (`/studio {slug}`); the Web UI build already saves the story to the checkpoint
- Add a Studio step after Close the Loop in the Web UI build, and a page to run it on any demo in My Demos
- Offer it as an optional add-on at the end of `/build-demo`

### Agentforce action trigger for close-loop
- P2: "create follow-ups for the at-risk accounts" as an Agentforce action
- Default trigger for Tableau Next builds once available
- Replaces the Slack button trigger for Next demos

### Terminal setup (`setup.py`) — untested automatic path (low priority)
- The automatic Salesforce setup was tested end to end in the Web UI on a fresh org (2026-11-06). The terminal wizard (`python3 setup.py`, also used by `/setup`'s fallback) calls the same `org_bootstrap.py` steps, but its prompts haven't been run against a real org.
- Low priority: the Web UI is the main way SEs set up AIO now. Run it once against a fresh org if terminal setup issues are reported.

### Polished CRMA mode
- Today's CRMA output is one dataset + one dark-theme dashboard from `crma_golden_template.json`. `CRMA_BUILD_PLAYBOOK.md` (SE-contributed, ATI Restoration build) documents the shapes for a much more polished build
- Candidates, roughly in value order: light branded cards (white, rounded, brand tints); KPI tiles with %Δ arrow + "vs prior 30 days" + sparkline; worst-first table with colored status dots and severity rank; `pie` + `inner` donuts with center counts; `pillbox` filters past 2
- Later: multi-dashboard nav (needs update-in-place PATCH, done), record links in a new tab via an `analytics__Dashboard` LWC, segmented filter LWC with live counts
- Needs render checks in the browser each round — a successful POST doesn't mean it renders (playbook §0 rule 5)

### CRM Analytics answers in the AIO assistant (crma-beta MCP)
- The CRM Analytics MCP server (`crma-beta`) is activated by setup and works with AIO's MCP login (tested 2026-11-11). Next: let the Web UI's Ask Claude assistant answer analytics questions from a demo org's CRMA data ("what's our win rate by region in Revenue Insights?") by calling `list_datasets` → `get_dataset` → `get_xmd` → `execute_query`
- Design decisions first: the assistant is read-only and can't call an org today (by design). This would be its first org access, so pick which connection it uses, show the SAQL it ran, and cap calls per question (each one costs Flex Credits)
- Keep `get_dashboard` out of the assistant (hundreds of KB per dashboard); summarize from `list_dashboards` + the datasets instead
- Reuse `web-ui/mcp_client.py` (make the endpoint a parameter, use `org_bootstrap.crma_mcp_url()`)

### Existing Next SDM loader for close-loop
- P3: load an existing Tableau Next SDM (not built by AIO) so close-loop can analyze its data
- Enables close-loop on demos the SE already has without rebuilding

### Demo video output (from salesforce-internal/demo-video-producer)
- Optional: a narrated MP4 from the story, the `Say:` lines and dashboard URLs. Their pipeline: `beats.json` → Gemini/org voices → Playwright recording with a visible cursor → Swift assembler. macOS-only (`swift`), the org voices are undocumented internal calls, and the brand fonts/artwork are Salesforce-internal, so it can't ship in AIO's repo. Evaluate as a separate integration
- Still open from the same review: story-generation prompts (name the AI feature, frame the audience credibly, make the proof step about one named entity), and a `Say:` line per Pulse/Concierge step if a spoken script is wanted (the presenter-ready walkthrough changes shipped in v2.51.0)

## Completed

### Transfer Assets for CRM Analytics (2026-12-11)
- `/transfer-assets --kind crma` and the Web UI's **Asset type** toggle: CRM Analytics dashboards copy with the datasets they read (rows, labels, colours) into one new app, checkpointed, with a read-only plan, a row-count and totals check against the source, and a remove that deletes only what it created. Engine: `crma_transfer.py`. Verified Tableau Next & Slack → AIO Dev2 with a 49,152-row dashboard
- Left: recipes and dataflows (a recipe-written dataset copies as a snapshot), LWC deploy and image upload for widgets that need them, lenses (out of scope: dashboards only), multi-value fields, copying a managed app (install it in the target instead)

### Data app as a build output, with customer branding (2026-12-07)
- A **Data App** output on the Build page (and an offer at the end of `/build-demo`), for Pulse and Next builds: once the build finishes, AIO builds a data app on the demo's own semantic model or Pulse datasource with the story, through the existing `dataapps` engine, with Claude's design questions on the form. A **Use customer branding** checkbox pulls the company's logo, colors and fonts from its site (`customer_qa.brand`) and builds the app with them. Tested first on the Virgin Voyages demo (2026-12-07): normal build data is enough for a data app that tells the story on both platforms

### Data Apps for Tableau Next and Tableau Cloud (2026-11-23)
- Homepage cards + `/data-app`: Claude designs the app from the data and the demo's story; AIO checks every query against the data, then publishes (Next: tableau-next-pilot MCP data app tools into a workspace; Cloud: a `.twbx` from the tableau-mcp template, published with TSC and rendered back as an image)
- Revise with feedback (a new version of the same app), remove only the app. Engine: `dataapps/`

### Roadmap voting in the Web UI (2026-11-12)
- Home page panel: each SE ranks a top 3 (3 / 2 / 1 points) across Top Priorities and Ideas from SEs (live immediately); Suggest an idea. Anonymous, capped per install per day
- Stored in the Tableau Next & Slack org behind the public AIO Roadmap Site; synced to Data Cloud and shown in the AIO Roadmap Votes Tableau Next dashboard

### CRM Actionability + Close the Loop in the Web UI
- The Tableau Next build's actionability option creates the CRM records, then a Close the Loop step (`/close-loop/<slug>`) picks Slack or Chatter and deploys the Flows
- Standalone `/close-loop` remains for Pulse/CSV demos and post-build use

### Zero-click Salesforce org setup (2026-11-04 → 2026-11-06)
- `org_bootstrap.py`: AIO deploys its own External Client Apps, activates the Tableau Next MCP servers, and finds or creates the Ingest connector. Users only log in through the browser.
- Web UI automatic setup with a progress bar; Claude credentials read from Claude Code's settings (`claude_credentials.py`)
- Verified end to end on a fresh org. Manual: Data Cloud provisioning and the `TableauPilotMCPServerEnabled` permission

### close-loop and studio integration (2026-10-19)
- Applied jzitko's two patches (close-loop + studio)
- Decisions: FLS grant non-fatal, Section 3 untouched, studio standalone only, cp["story"] on every build
- Both features available as standalone commands
