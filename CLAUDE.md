# AIO Analytics Builder

A Claude Code skill for Tableau and Salesforce Solutions Engineers to rapidly build compelling demo assets across three platforms: Tableau Pulse, Tableau Next, and Salesforce Data Cloud.

## CRITICAL: Read ENGINEERING_GUIDELINES.md first

Before writing ANY code, read `ENGINEERING_GUIDELINES.md` in the project root. It defines the core principle: **use deterministic modules over variable code generation.** Every reusable module (`data_generator.py`, `template_deployer.py`, `data_validator.py`, `viz_builder.py`, etc.) must be used instead of writing fresh inline code. This ensures consistent, first-time-correct builds across all sessions.

## CRITICAL: Troubleshooting rules

**When you encounter an error during a `/build-demo` run, follow this order EVERY time:**

1. **Check the Known Pitfalls section below FIRST** — most errors are already documented with exact fixes
2. **Check the `/build-demo` skill instructions** — the correct payload format, field names, and API patterns are already specified there
3. **Check existing working demo scripts** in `demos/` — if another demo built successfully on the same org, copy its exact pattern
4. **Only if the error is genuinely new** (not in Known Pitfalls, not in the skill, not in any working script) — then troubleshoot independently

**NEVER:**
- Research or web-search for solutions to API errors that are already documented in this file
- Guess at payload formats when the `/build-demo` skill specifies the exact format
- Rewrite working patterns from scratch when you can copy from a working demo script
- Spend multiple retries on an approach that contradicts what's documented here

**When you fix a genuinely new issue**, add it to the Known Pitfalls section so it's solved permanently for all future builds.

## Demo design principle — conversational analytics

Every demo should let the audience *solve a problem*, not just see a chart. Design data and dimensions so the demo can answer a sequence of questions:

1. **What is wrong?** — The primary metric signal makes the problem unmissable within 10 seconds
2. **Where is it worst?** — Dimensions like Vertical, Region, Size Band let the presenter filter to the segment driving the decline
3. **Why is it happening?** — Supporting metrics and category breakdowns explain the cause (e.g. voluntary plan enrollment drops before overall enrollment — cost sensitivity)
4. **Who is most at risk?** — Fine-grained dimensions (Plan Cost Tier, Workforce Type, State) let the audience identify specific clients or groups to act on
5. **What do we do now?** *(optional — only when the demo includes close-the-loop)* — `/close-loop` turns the at-risk finding into a live follow-up in the org (Tasks / Case / Campaign via Flows) with a Slack or Chatter notification the audience triggers during the meeting

**Dimension design rules:**
- Always denormalize categorical dimensions into the fact table. One fact DLO is the simplest, most reliable SDM, and relationships only keep their join when posted with the `criteria[]` payload (see Known Pitfalls). Every field the audience might filter by must be a column on the fact row.
- Add at least one dimension that explains *cost or effort* (e.g. Plan Cost Tier, Deal Size Band) — this is almost always the root cause the audience cares most about
- Add at least one dimension that explains *who/where* (Region, Vertical, Size Band) — segmentation is the first move in any analytical conversation
- Category breakdowns (e.g. Medical vs Dental vs Voluntary enrollment) are more valuable than aggregate totals — they reveal *which* component is driving the change

**Signal design rules for drillable stories:**

- **Differentiate signal magnitude by segment** — never apply the same signal multiplier to all rows. Assign per-segment multipliers so that filtering reveals a story rather than confirming the overall average. One or two segments should be the clear culprit (multiplier 1.5–2.5×), one or two should be moderate (0.8–1.2×), and at least one should be flat or slightly improving (0.0–0.3×). Example for a participation decline: President's Club drops 30%, Mid-Market drops 15%, SMB is flat, Enterprise actually ticks up slightly — the average hides this until you filter.

- **2D compound multiplier tables for the deepest drill path** — the most compelling demos have a "compound story": overall down 20% → filtered to Program Type X down 35% → filtered to Program Type X + Region Y down 45%. Implement by assigning 2D multipliers keyed on `(dim1_value, dim2_value)` tuples for the primary culprit segment only; all other program types get flat scalar multipliers. Pattern:
  ```python
  # President's Club uses 2D: region × size band
  PC_COMPOUND = {
      ("Northeast", "Mid-Market"):       2.2,   # steepest — the reveal
      ("Northeast", "Small Enterprise"): 1.9,
      ("West",      "Mid-Market"):       1.8,
      ("West",      "Small Enterprise"): 1.6,
      ("Midwest",   "Mid-Market"):       1.0,   # moderate
      ("South",     "Mid-Market"):       0.6,   # barely moves
      ("South",     "Global"):           0.3,
  }
  # Other program types: flat scalar (not 2D)
  if prog == "Sales Contest":      combined_mult = 0.55
  elif prog == "Quota Attainment": combined_mult = 0.35
  elif prog == "Channel Partner":  combined_mult = -0.10  # counter-trend
  else:  # President's Club
      combined_mult = PC_COMPOUND.get((client["region"], client["size_band"]), 1.0)
  ```
  The resulting demo narrative: "Overall down 25% → President's Club down 38% → Northeast President's Club down 45% → Northeast Mid-Market President's Club down 50%."

- **Counter-trend segment** — assign a small negative multiplier (e.g. `-0.10`) to one segment so it trends slightly upward while everything else declines. This makes the overall average misleading on purpose — the counter-trend segment props up the average and masks the severity in the culprit segment. The "aha" moment is when the audience sees Channel Partner is actually *improving* while President's Club is cratering. Never set counter-trend multiplier below -0.15 or the upward trend becomes implausibly obvious.

- **Signal ramp shape** — use `"accelerating"` (quadratic) as the default signal shape, not linear. Accelerating = slow at first, steeper toward the present, which mirrors how real problems manifest. The ramp function:
  ```python
  def signal_ramp(d, onset=SIGNAL_ONSET, shape="accelerating", duration=3):
      months_from_today = (d.year - TODAY.year) * 12 + (d.month - TODAY.month)
      months_from_onset = months_from_today - onset
      if months_from_onset <= 0:
          return 0.0
      progress = min(1.0, months_from_onset / duration)
      if shape == "accelerating": return progress ** 2
      if shape == "ramp":         return progress
      if shape == "step":         return 1.0 if progress >= 0.3 else 0.0
      return progress
  ```
  `onset` is a negative integer (months before today when the signal starts). `duration` is how many months until the signal reaches full magnitude. Set `SIGNAL_MAGNITUDE` higher than you think you need (0.45–0.55) — the accelerating shape keeps early months nearly flat, so the effective visible decline is smaller than the magnitude parameter.

- **Noise scale by size band** — smaller/lower-volume segments need more noise to look realistic; larger segments should be smoother:
  ```python
  NOISE_SCALE = {
      "Small Enterprise": 0.022,
      "Mid-Market":       0.016,
      "Large Enterprise": 0.011,
      "Global":           0.007,
  }
  ns = NOISE_SCALE[client["size_band"]]
  participation = max(0.05, base * (1 - SIGNAL_MAGNITUDE * p_ramp) + np.random.normal(0, ns))
  ```

- **Supporting metrics lag the primary** — multiply supporting metrics by `0.7×` the primary ramp and use `SUPPORTING_MAGNITUDE` (typically 0.65–0.75× of `SIGNAL_MAGNITUDE`). This creates the story sequence: Redemption Rate drops first → Points Per Rep follows → Participation Rate declines → Goal Achievement Rate confirms. Never have all metrics move simultaneously at full magnitude.
  ```python
  p_ramp = ramp * combined_mult          # primary metrics (Participation, Goal Achievement)
  s_ramp = ramp * combined_mult * 0.7   # supporting metrics (Redemption, Points Per Rep)
  active_reps uses s_ramp * 0.5         # headcount lags even more
  ```

- **The data follows the story's `signal_plan`** (Web UI builds): `{culprit: {dimension, value}, culprit_detail: {dimension, value}, counter_trend_metric, onset_months_ago}` is generated with the story, and `apply_signal_plan()` + `generate_data()` make that segment the culprit, the detail value the steepest drill cell, the counter-trend metric rise, and the onset match. Without it the culprit was random and the walkthrough named a different segment than the data showed. In `/build-demo` scripts, set the multipliers from the story's named segments the same way. Never let them be random
- **Background realism is automatic** — both generators (`data_generator.generate_demo_data`, Web UI `generate_data`) apply `data_generator.Realism` before the signal: segment levels (size-type values like Enterprise/Mid-Market/SMB rank in order on money/volume metrics), yearly seasonality, per-segment drift + AR(1) monthly shocks, and noise relative to the value. Without it, segments averaged to the same value and trend lines sat flat until the signal. Tune with `variability` (0 = off, 1.0 default, 1.5 noisier; Web UI: `advanced.variability`). The primary signal is scaled by `signal_scale()` so the worst segment drops at most 45% while every segment keeps its designed ratio. Don't hand-roll noise or clamp each segment separately in demo scripts
- **The signal is verified, not assumed** — `signal_verifier` checks every generated dataset against the culprit / drill-down / counter-trend the story names. Before it, ~1 in 8 Web UI draws had a neighbouring segment looking worse than the named culprit (realism drift swamping the signal); now a miss is redrawn. Noise is measured from the data (the same 3-month-vs-baseline change taken at earlier points before the onset, pooled over segments), so one z cutoff (2.5) holds for a quiet and a noisy background: a gentle story passes at `variability` 0 and fails at 1.5, and a story with no signal doesn't pass (month-to-month differences understated the noise ~3x and let 1 in 5 through). Every check compares the mean per row, so Sum metrics work at daily/weekly grain (a monthly sum read the partial current month as a crash). A plan the data can't meet (value not in the data, culprit off the signal dimension, counter-trend = primary) isn't redrawn (`fixable_by_redraw`). A draw that still fails is kept with a warning; `story_config["signal_check"]` (Web UI) / `df.attrs["signal_report"]` hold the report and the cutoffs used. Don't hand-roll lift checks in demo scripts
- **Base value variation per client** — assign each client a randomized base value (e.g. `base_participation = random.uniform(0.62, 0.82)`) so the starting levels vary realistically. Without this, all clients start at the same value and the data looks synthetic at a row level.

- **Client roster construction** — build a full cross-product of all dimension combinations (vertical × region × size × N clients per cell) with N=2. This ensures every filter combination has data. Use `random.choice(PROGRAM_TYPES)` to assign program type so distribution is approximately even but not perfectly balanced.

## What this does

- **/setup** — Guided one-time setup: connects to Tableau Cloud (PAT) and Salesforce. For Salesforce, `org_bootstrap.py` deploys AIO's External Client Apps and finds or creates the Data Cloud ingest connector, so the user only logs in through the browser (manual ECA steps remain as a fallback)
- **/build-demo** — Story-driven demo builder: generates synthetic data with engineered signals, then offers three outputs:
  1. **Tableau Pulse** — publishes a .hyper datasource and creates Pulse metric definitions + group subscriptions
  2. **Tableau Next** — pushes data to Data Cloud, builds a Semantic Data Model, metrics, visualizations, and dashboard
  3. **CSV export** — exports the generated dataset for manual use in any viz tool
- **/close-loop** — Optional final step (offered at the end of `/build-demo`, or run standalone on any `demos/{slug}/`): deploys Flows that create the story's follow-up records and notify the team in Slack (or Chatter). Slack is configured here only, never in `/setup`
- **/studio** — Tableau Studio Agent skills pre-loaded with the demo's story (aio-story, aio-autobuilder, aio-audience, plus custom skills Claude writes on request). Offered after close-loop at the end of `/build-demo`, or run standalone on any `demos/{slug}/`, an outside CSV/.hyper/.tdsx, or a published Tableau datasource. Needs no org
- **/seed-service-insights** — Loads a story into an org's real Tableau Next Service Insights: cases in CRM (on a Rev Intel demo's accounts when there is one) and Agent Work, presence, case history, emails and CSAT through custom objects mapped onto the standard DMOs. Engine: `serviceinsights/seed.py` (also the Web UI's Configure Service Insights page, marked Advanced)
- **/deploy-service-insights** — A standalone copy of Service Insights (3 dashboards) on any org with Data Cloud, backed by a CSV snapshot of the seeded story (dates moved to the deploy week, the deploying user as one of the agents). Engine: `serviceinsights/deploy.py` on the Sales Insights deploy engine (also the Web UI's Deploy Service Insights page, which shares `insights_deploy.html` and the `/api/<kind>-insights/*` routes with Deploy Sales Insights)
- **/transfer-assets** — Copies Tableau Next dashboards (vizzes, SDM, calcs, metrics) from one org to another through the Package & Deploy service. When the target lacks the data it creates the stream and copies the rows from the source. Read-only on the source; checks every metric against the source at the end. Engine: `transfer_assets.py` (also the Web UI's Transfer Assets page)
- **/data-app** — Builds a data app on any semantic model (Tableau Next) or published datasource (Tableau Cloud), standalone (homepage cards Data Apps for Tableau Next / Cloud). Claude designs the page from the data and the demo's story; AIO runs every query against the data, then publishes (Next: the tableau-next-pilot MCP data app tools, into a workspace; Cloud: a `.twbx` from the tableau-mcp template, published with TSC and rendered back as an image). Revise with feedback through the page's chat (questions answered by the chat model, changes run a revise with the recent conversation, `undo` puts the previous version back), remove only the app. **No data yet:** "Describe it" has Claude design an event-level data model from the SE's description, generates a year of mock data with the problem engineered in (signal-checked), loads it and saves it as an AIO demo, then builds the app on it. Before a build the page asks 3-4 design questions Claude tailors to the brief (colors, theme, imagery, what leads); every app is designed fresh, with no template. Engine: `dataapps/` (CLI `python3 -m dataapps next|cloud sources|build|describe|remove`, `cloud repackage`)
- **/customer-qa** — Answers a customer's questions (objections, migration worries, evaluation questions, pasted or from a transcript/doc) on one branded page: each question is a card that opens to the answer, a side-by-side checklist and optional mini charts. AIO pulls the logo, colors and fonts from the company's site; Claude researches the answers from official docs and writes the spec; AIO checks it (no people's names, outcome badges not grades, no offers of work) and builds a standalone HTML file (opens offline, no login) and optionally the same page as a Tableau Cloud data app. Also a Web UI page (homepage card **Customer Q&A**, `/customer-qa`): brand → paste/upload questions → draft (AIO's own Claude call: `customer_qa.py draft`) → revise with feedback → build (HTML preview + download) → publish / remove. Engine: `customer_qa.py` (CLI `brand | draft | check | build | remove`)
- **/update-rev-intel** — Tailors a shared demo org's Revenue Intelligence data (Revenue Insights + Einstein Account Management) to one customer and use case: re-skins a pool of accounts, generates ~2 years of opportunity/renewal history with an engineered story, builds the team (7–9 leads under the sales leader), territories and quotas, then refreshes CRM Analytics in order. Engine: `revintel/` (CLI `python3 -m revintel demos/{slug} inspect|plan|apply|team|roll|add|refresh|reset`, also called by the web UI)

## Project structure

- `connections.py` — all auth logic; import this everywhere, never inline credentials
- `aio_http.py` — `requests` with a default timeout (15s connect, 10 min between bytes). In AIO modules write `import aio_http as requests` (or `as req`) instead of `import requests`; calls, exceptions and mocks work the same, and a call that passes its own `timeout=` keeps it. No shared session, cookies or retries. Tests: `python3 -m unittest tests.test_aio_http`
- `oauth_flow.py` — Salesforce OAuth browser flow (port 8080 callback)
- `setup.py` — setup wizard logic called by /setup
- Web UI themes — light (the base styles in `static/css/style.css`), dark (`body.dark-theme`) and Brad's (`body.brad-theme`). Brad's theme is in `static/css/theme-brad.css`, on top of light: warm crema surfaces, espresso text, a red accent, no looping animations, written for someone dark mode gives migraines. The picker is in `base.html` (`#theme-menu`) and `static/js/app.js` (`THEMES`, `setTheme`). The choice is saved as `localStorage['aio-theme']` (`light|dark|brad`). A new theme needs a body class, a CSS file loaded in `base.html` and a `THEMES` entry. Light-theme rules written as `body:not(.dark-theme)` also apply to Brad's, so override them in its file
- `web-ui/assistant.py` — the Web UI's "Ask Claude" assistant (Claude Sonnet 5.5 with a tool loop). Read-only tools: search/read AIO docs (CLAUDE.md, guides, skill files), list and read files under `demos/` (secret-looking keys redacted, credential files refused), recent job logs from the server, the connections list. It can't write, run commands, call an org or read `config.json`. Add new docs to `ROOT_DOCS`/`DOC_GLOBS` and new pages to `PAGE_HINTS`
- `claude_credentials.py` — finds the Claude credentials for AIO's own Claude calls (Web UI chat + story generation, revintel drafting): Claude Code session env → `~/.claude/settings.json` `env` (the Salesforce rollout's gateway URL, token and CA bundle) → keys saved in config.json. A key the user saves explicitly (`ai_preference: "saved"`) wins. Never read Claude credentials anywhere else
- `org_bootstrap.py` — zero-click Salesforce org setup: Salesforce CLI login → deploy/reuse the two AIO ECAs (`AIO_Analytics_Builder`, `AIO_MCP_Client`) → read consumer keys → wait until live → AIO OAuth with no secret → find/create Ingest connector → save profile. CLI: `preflight | login | apps | wait | authorize | mcp | all`. Used by /setup Step 4-Auto, `setup.py` and the Web UI setup wizard
- `config.json` — per-SE credentials (gitignored, never commit)
- `config.json.template` — safe to commit, shows required fields
- `demos/` — generated demo scripts and exports land here
- `signal_verifier.py` — reads the generated DataFrame back and checks the story landed: the named culprit is the worst segment, above the measured noise (z >= 2.5), siblings stay quieter, the drill-down cell is >= 1.15x the rest of the culprit, the counter-trend metric improves. `generate_demo_data` (culprit from `signal_plan=` or the multipliers) and the Web UI `generate_data` (from `signal_plan`) call it and redraw a missed draw (3-4 tries, best kept). Tests: `python3 -m unittest tests.test_signal_verifier`
- `walkthrough_nav.py` — contents table + collapsible sections for HTML walkthroughs (`add_nav`), applied by every walkthrough writer
- `walkthrough_shots.py` — pictures for a demo's HTML walkthrough (Next/CRMA dashboards in the org through the sf CLI + Playwright; the Pulse workbook through TSC). `python3 walkthrough_shots.py <slug>`; builds call `builder.take_walkthrough_pictures()`. Checkpoint key `walkthrough_shots`
- `viz_templates.py` — chart template definitions and auto-recommendation logic
- `viz_builder.py` — builds complete viz API payloads from templates + SDM field map
- `viz_validator.py` — 17-rule pre-POST validation engine; run before every viz POST
- `dashboard_builder.py` — layout patterns and dashboard payload assembly
- `style_defaults.py` — font/line/shading/encoding builders with brand color support
- `crma_uploader.py` — CRM Analytics dataset upload (metadata + base64 CSV + poll)
- `crma_dashboard_builder.py` — CRMA dashboard state builder (SAQL steps + chart widgets + layout); `upsert_dashboard()` PATCHes an existing dashboard in place
- `CRMA_BUILD_PLAYBOOK.md` — SE-contributed CRMA patterns (crash list, widget cookbook, lenses, LWCs in dashboards, branding). Read before building or changing anything CRMA beyond the golden template
- `twb_builder.py` — Tableau Desktop workbook (.twb) generator: creates worksheets (bar, line, multi-line, dual-axis) + dashboard with Pulse metric tiles, publishes via TSC
- `prep_flow_builder.py` — Tableau Prep flow generator for auto-refreshing Pulse dates (builds .tflx with embedded CSV + DATEADD(Day_Offset, TODAY()) calc + PublishExtract output)
- `crm_upserter.py` — Salesforce CRM record upsert (External ID field creation via Tooling API, batch upsert via Composite Collections API, SOQL query helper)
- `close_loop.py` — /close-loop engine: story analysis → action/trigger plan → Flow generation → Metadata API deploy → activate → walkthrough Section 7. CLI: `preflight | slack-check | plan | build | test | reset | remove`
- `close_loop_flows.py` — Flow metadata XML generators (follow-up, notify, alert, screen, signal) + `package.xml`
- `setup_slack.py` — saves Slack IDs to `profiles.{key}.slack` and runs the read-only Slack check; called by /close-loop only when the user picks Slack
- `studio_skills.py` — /studio engine: story derivation (reuses `close_loop.analyze_story`) → `demo-story.md` → skill folders + `install.sh` + README → walkthrough Section 8. Also imports outside sources and validates custom skills. CLI: `story | generate | custom | install | status`
- `roadmap_votes.py` — Web UI roadmap voting: lists items, sets each voter's ranked top 3 (1st = 3 points, 2nd = 2, 3rd = 1) and adds SE suggestions through the public AIO Roadmap Site on the Tableau Next & Slack org (`Roadmap_Item__c`, `Roadmap_Vote__c`, Apex `AIORoadmapApi`; metadata in `roadmap/`). Voters are anonymous install IDs in `~/.aio/roadmap_voter_id`. ROADMAP.md's `## Top Priorities` list is the curated source: after editing it, run `python3 roadmap_votes.py sync` (owner, needs the sf CLI alias). Dashboard: `python3 roadmap/build_dashboard.py` (AIO Roadmap Votes workspace; builds the CRM data stream too, `--rebuild-stream` after adding fields to `Roadmap_Vote__c`)
- `serviceinsights/` — Service Insights, two parts sharing one package. `capture.py` (+ `mappings`): the 3 source dashboards → `package/` with a data contract keyed by DMO that names each field's CRM source. `seed.py` + `generate.py` + `objects.py` (/seed-service-insights): the story generator (signal-checked) and the org loader (Case flows paused during the case load, checkpoint `demos/{slug}/service_checkpoint.json`). `snapshot.py`: the seeded org's DMOs → `package/data/*.csv.gz`. `deploy.py` (/deploy-service-insights): `salesinsights/deploy.py` with a Service `Product` (package, source-org guard, viz API v68.0 / minorVersion 10, the snapshot as data). Rev Intel's `cases`/`touches` skip cases with `Case.Demo_Case_ID__c` set
- `transfer_assets.py` — /transfer-assets engine: package (source, read-only) → find or build the target's Ingest DLOs (schema + stream + row copy) → patch DLO names → deploy (first dashboard creates the workspace + SDM, the rest reuse it) → verify metrics vs source. CLI: `list | package | plan | run | verify | remove`; checkpoint `demos/{slug}/{slug}_transfer_checkpoint.json` (`created` lists what `remove` may delete)
- `dataapps/` — /data-app engine. `next.py`: SDM profile → probes through the semantic engine gateway → Claude writes `src/app.spec.json` + the page (against `assets/next_reference.md`) → `check_app` runs every query and checks imports/ids → MCP `create_data_app` / `edit_data_app` / `publish_data_app` (server build check; findings go back to Claude) → deploy → workspace check. `cloud.py`: VDS read-metadata → probes → Claude writes VDS queries + `app.js` against AIO's runtime `assets/cloud/aio.js` (charts, filter bar, KPIs; `cloud_reference.md`) → every query run through VDS → `.twbx` from the tableau-mcp template (`assets/cloud/`, Apache-2.0; NOTICE.md) → TSC publish → view image. `scenario.py` ("Describe it"): Claude designs the scenario JSON (entity, events per day, dimensions incl. `per_entity` and `derived_from` + `map`, `layout` positions on a 0-100 grid, measures with `distance` costs, the `signal`) → `design_problems()` checks it (one fix round) → `generate()` writes AIO's fact schema (Record ID, Date, Day_Offset, Entity ID, dims, measures, `<Thing> X/Y` helper measures with `no_metric: true`) → `signal_verifier` (3 draws) → load: Next via `builder.next_build(build_config={"data_only": True})` (stream, ingest, SDM, Display Date, metrics; no vizzes, Concierge or walkthrough), Cloud via `tdsx_builder` (project + self-healing datasource) → `{slug}_checkpoint.json` like any AIO demo. Checkpoint `demos/{slug}/{slug}_data_app_{next|cloud}.json` (slug = the source's AIO demo folder when there is one). Tests: `python3 -m unittest tests.test_dataapps`
- `customer_qa.py` — /customer-qa engine: `brand` (logo + main color from the logo's pixels, palette, fonts from the site's CSS → `{slug}_qa_brand.json`, `data_app_logo.<ext>`), `draft` (the Web UI's path: Claude pulls the questions out of the pasted text/transcript, AIO searches DuckDuckGo and keeps only help.tableau.com / help.salesforce.com / docs.salesforce.com results (`site:` queries return nothing there), reads the top 2 readable pages per question (Salesforce Help is script-only, so those are read in Playwright's Chromium), Claude writes the spec with `revintel/llm`, `check` runs with one fix round; `--feedback` revises against the saved `{slug}_qa_research.json`; the SE's company, comparison, names and theme always override Claude's), `check` (spec structure + tone rules: `exclude_names`, grading badges, offers), `build` (fixed Q&A dataset → self-contained HTML + picture; with `--profile --project` a datasource + Tableau Cloud data app through `dataapps.cloud`, refusing to overwrite same-named content it didn't create), `remove`. Spec `demos/{slug}/{slug}_qa.json` (format in `.claude/commands/customer-qa.md`). The page is the Cloud runtime's `app.cards` (expandable cards: `single` accordion, checklist, mini charts; `AIO.start` takes `font` and `logo`). Web UI routes `/api/customer-qa/*` (jobs in `QA_JOBS`, polled; files served only from the Q&A's own folder). Tests: `python3 -m unittest tests.test_customer_qa`
- `deps.py` — keeps installed packages in step with `requirements.txt` after updates (web UI Update button, AIO Builder launcher, `/update`). Runs pip only when something is missing or too old. CLI: `python deps.py [--check] [--requirements FILE]`. Also downloads Playwright's Chromium once (`ensure_browser`, ~600 MB). Every screenshot (walkthrough pictures, data app pictures, Rev Intel screenshots) calls `deps.browser_ready()` first. It installs Playwright and Chromium if they're missing, because the Web UI's Update button runs the previous `deps.py` and the old `.command`/`.bat` launchers never run it. Add new dependencies to the **root** `requirements.txt` (installs and updates read that one, not `web-ui/requirements.txt`) as `name>=minimum,<next major`, with no comment lines (`deps.py` and `install.py` parse the file themselves). `requirements-known-good.txt` records a full set of versions AIO was verified on; nothing installs from it
- `crma_refresh.py` — refreshes CRM Analytics apps after CRM data changes: discovers the recipe chain from the datasets the apps' dashboards use, then runs Data Sync + recipes in dependency waves. CLI: `--org <alias> --apps <App_API_Names> [--plan] [--skip-sync]`
- `revintel/` — /update-rev-intel engine: `generate.py` (deterministic story generator), `apply.py` (checkpointed, insert-only sf CLI bulk loads with backups), `team.py` (users, lead roles, quotas), `inspect_org.py` (read-only org survey + org facts → `out/inspect.json`), `build.py` (plan + story stats + config validation), `draft.py` (Claude drafts `config.json` + `pool_seed.json` from the UI answers and org facts, validated by `plan`; `--feedback` revises), `roll.py` (keeps a built demo moving: plays the days since the last roll through the open deals as small edits, dry run unless `--apply`; the config's `ROLL = {...}` tunes it), `adddeals.py` (adds new expansion deals on existing accounts for products they don't own; dry run unless `--apply`; `ADD = {...}`), `research.py` (web search + Claude suggest the UI's Q&A answers from the customer name; read-only, no org), `llm.py` (shared Claude calls and credentials), `account360.py` (Account 360: a near-exact copy of the SDO "Account Embedded" CRMA dashboard on the org's real Rev Intel datasets, for the Account record page; layout in `revintel/assets/account360_layout.json`; the web UI's Deploy Account 360 button); `opty360.py` (Opportunity 360: a near-copy of the SDO "Opportunity Embedded" dashboard for the Opportunity record page, sharing Account 360's queries; layout in `revintel/assets/opty360_layout.json`; CLI `opty360 [--plan]`; the record-page filter is on AD_Accounts with `$AccountId`, because filtering Opportunity2 would hide the account's other deals; gauges use 0-100 because their colour bands are 33/66 in their own units); `touches.py` (`touches [--apply]`: the featured deal's overdue task on a contact of the account, a logged call as an Event dated 31 days back (so `Opportunity.LastActivityDate`, which counts only closed activity, isn't blank; Activity2 flags any past-dated activity from the last ~22-28 days as overdue, tasks and events alike, so it must be older than that), a blank Next Step and the support cases, from `out/featured.json` that `walkthrough` writes; `roll --apply` runs it at its end because the roll rewrites next steps; config `FEATURED`), `cases.py` (`cases [--apply] [--reset]`: story-shaped support cases for the demo accounts; finds its own cases as those on `Account.Demo_External_ID__c != null` because a Case's Description can't be filtered); `ed_dataset.py` (`ed-dataset [--rows N] [--seed N] [--check]`: Einstein Discovery win-likelihood training CSV + open-deal CSV + data dictionary in `out/ed/`, the outcome drawn from a known logistic model so the story (competitor x compete-team engagement, quote status, decision-maker meeting, account win history) is in the data; `--check` fits a logistic regression and prints the held-out AUC); `ed_fields.py` (`ed-fields [--apply]`: the seven Opportunity fields an ED win-likelihood model needs plus the Competitor picklist values (and `--values` to fill them on the open deals, `--refresh-counts` for the two stored counts that go stale; `roll` runs the refresh), access via the `AIO_Demo_Field_Access` permission set; Tooling API, nulls stripped before a PATCH); `inspector_fix.py` (`inspector-fix [--apply]`: names the days-since column in the shared `Account_Inspector` WaveComponent, backup first); `ed-dataset --load` creates the one dataset `Opportunity_Win_Training`; `agent_model.py` (`agent-model [--apply|--reset]`: the Rev Intel demo team's data in the org's one shared **Revenue Intelligence** model + workspace for Concierge, reloaded for whichever demo runs (rows from other demos deleted; found in the org by name). Seven Ingest API tables (`aio_ri_*`): deals, deal products with dropped-at-renewal, cases, activities, quota attainment, EAM account health + peer averages from `AD_Accounts`, whitespace. Story-written business preferences, pushed through the MCP on every apply. `roll --apply` and `refresh` reload it and re-ask the questions; checkpoint `out/agent_model.json`); `agent.py` (`agent [--sdm] [--only] [--list]`: asks the talk track's questions to Concierge (`analyze_data`) and checks each answer for the story's names and for refusals; read-only; `out/agent_{sdm}.json`; `walkthrough` adds them as a Concierge prompts section). Customer specifics live in `demos/{slug}/config.py` (template `revintel/config_template.py`; example `demos/knowbe4_renewals/kb4_config.py`) or `config.json` (web UI)
- `sidekicks/studio/skills/` — the three Tableau Studio skill templates (generic; each falls back to asking for the story if `references/demo-story.md` is missing). Design: `sidekicks/studio/docs/studio-skills-design.md`

## CRM actionability (Tableau Next)

When `crm_actionable` is enabled for a Tableau Next build, AIO creates real Salesforce CRM records (Accounts) linked to the analytics fact data via a shared External ID. This closes the insight-to-action loop: the audience drills from a metric → identifies at-risk entities → clicks through to the actual Account record → triggers a Flow or Global Action.

**How it works:**
1. Data gen creates an `ACCOUNT_ROSTER` — one Account per entity in the demo, with standard SF fields (`Name`, `Industry`, `BillingState`, etc.) plus a demo-scoped `Demo_External_ID__c`: `crm_upserter.demo_external_id(slug, entity_id)` = `{slug}-{Entity ID}` (e.g. `acme_churn-E-0001`). The checkpoint's `crm_external_id_prefix` + the fact row's Entity ID gives the Account's ID
2. Phase 1b upserts these records via `crm_upserter.py` (Composite Collections API, 200 records/batch, idempotent)
3. Phase 4a adds the Account DMO to the SDM and creates a `ManyToOne` relationship from the fact DLO to Account on the External ID. **Not built today**: `/build-demo` moved this step out (see the Phase 4a comment in the skill) and Web UI builds never had it, so steps 3-4 describe the design, not what a build creates. Two things to solve first: the org's `Account_Home` stream has to carry `Demo_External_ID__c` (fields can't be added to a stream over the API, see Known Pitfalls), and the join needs a calc dimension on the fact side that prepends `crm_external_id_prefix`
4. Concierge can now answer "which accounts are at risk?" and return results linked to real Account records

**Key patterns:**
- `ensure_external_id_field(sf_token, sf_instance, "Account", "Demo_External_ID__c")` — creates the custom field via Tooling API if it doesn't exist (one-time per org)
- `upsert_crm_records(sf_token, sf_instance, "Account", "Demo_External_ID__c", records)` — returns `{external_id: sf_record_id}` mapping
- Account DMO discovery: list DMOs in default dataspace, find `category: "Standard"` + name starts with `"Account"`
- Relationship: `joinType: "Auto"`, `cardinality: "ManyToOne"`, join on `entity_key__c` → `Demo_External_ID__c`

## Walkthrough document format (.docx)

Every demo build generates a `{slug}_demo_walkthrough.docx` file. **All walkthroughs must follow this consistent structure.** The sections included depend on the build type (Pulse vs Next), but the format within each section is identical across all demos. Reference implementation: `demos/mcgough_labor_productivity/mcgough_labor_productivity_demo_walkthrough.docx` (Pulse), `demos/bi_worldwide_sales_incentive/bi_worldwide_sales_incentive_concierge_walkthrough.docx` (Next).

**Pictures in HTML walkthroughs:** `walkthrough_shots.py` captures what a build made, and the walkthrough embeds the pictures inline (base64, so the file stays self-contained):
- Tableau Next dashboard (`/tableau/dashboard/{name}/view`, captured in the org) at the top of Concierge Prompts
- CRM Analytics dashboard (captured in the org) under Dashboard Navigation
- the Pulse demo's workbook dashboard (rendered with the PAT, which shows the Pulse metric tiles) under Demo Click Path

Every Web UI build takes them as its last step. My Demos → **Retake pictures** takes them again. Org captures sign in through the Salesforce CLI and need Playwright's Chromium, which `deps.py`/`install.py` download. Pulse metric pages aren't captured (no browser session from a PAT). A **Data Apps** section (H1, last) lists any data apps built on the demo, with each app's picture and link.

**HTML walkthroughs** get a contents table and collapsible sections from `walkthrough_nav.add_nav()` (a script that builds both in the browser from the page's `<h1>` sections). Keep sections as plain top-level `<h1>` headings: close_loop and Retry Concierge edit the file by finding them, and sections they add join the contents automatically. `python3 walkthrough_nav.py` adds it to existing files. Rev Intel builds write their own walkthrough (`revintel/walkthrough.py`): a Revenue Insights + EAM click path, plus an Account 360 record-page step once `account360` has run (its numbers read live from the dashboard's queries).

### Section 1 — Demo Scenario (ALL builds)
- **H1:** "Demo Scenario"
- **H2:** "About {Company}" — one paragraph describing the company, their industry, scale, operating model, and why this use case matters to them
- **H2:** "Audience & Story" — audience line (persona + title), then a paragraph describing the story the demo tells (what's wrong, where it's concentrated, the root cause, and the counter-trend)

### Section 2 — Metrics Reference (ALL builds)
- **H1:** "Metrics Reference"
- Intro paragraph: "Each metric below includes its definition and why it matters to the client..."
- **H2** per metric with two bold-labeled paragraphs:
  - **"What it measures:"** — technical definition, aggregation type, signal direction, benchmarks/thresholds
  - **"Why it matters:"** — business context for this specific audience; what decision it informs, what it signals when it moves

### Section 3 — Demo Click Path (Pulse) / Concierge Prompts (Next)

**For Pulse builds — Demo Click Path:**
- **H1:** "Demo Click Path"
- Intro paragraph: "Each step below shows the action to take in Pulse followed by what the audience will see."
- **H2** per step with a drill-down title (Opening, Drill 1 — Sector, Root Cause — Trade, Counter-trend, Action, etc.)
- Each step has:
  - **"Action:"** (bold) — what to click/filter in Pulse
  - **"Audience sees:"** (bold) — what the sparkline/data reveals at this step

**For Tableau Next builds — Concierge Prompts:**
- **H1:** "Concierge Prompts"
- Intro paragraph: "Each step below shows the question to ask followed by the expected Concierge response..."
- Same H2-per-step structure, but with:
  - **"Ask:"** (bold) — the quoted question to ask Concierge
  - **"Expected response:"** (bold) — the AI's answer text (captured live from the Insights API when available, or written from known data when API is unavailable)

**Prompt/step sequence pattern** (adapt to use case):
1. Opening (surface-level metric view)
2. Drill 1 — primary dimension (where is it worst?)
3. Drill 2 — secondary dimension within the culprit
4. Root cause (what's driving it?)
5. Leading indicator (what moved first?)
6. Consequence (what broke downstream?)
7. Counter-trend (the benchmark that proves it's not systemic)
8. Financial impact (what's the cost?)
9. At-risk identification (who specifically needs action?)
10. Action/Summary (what to do next)

### Section 4 — Pulse Discover Questions (Pulse builds only)
- **H1:** "Pulse Discover Questions"
- Intro paragraph: "Each question below was asked to Pulse Discover at build time. The responses are live AI-generated answers based on the actual demo data."
- **H2** per question (Q1, Q2, Q3, etc.) with:
  - **"Ask:"** (bold) — the quoted question sent to the Pulse Discover API
  - **"Expected response:"** (bold) — the live AI-generated answer captured from the `POST /api/-/pulse/insights/brief` endpoint
- Questions should mirror the demo click path story arc (overall trend → worst segment → drill deeper → root cause → supporting metrics → counter-trend → action)
- These are **real API responses**, not hand-written — they are captured during the build by sending each question to the Brief API with the metric context

### Section 5 — Setting Up Goal Lines (Pulse builds with goals defined)
- **H1:** "Setting Up Goal Lines"
- Intro paragraph: "The datasource includes target columns for easy goal setup in the Pulse UI:"
- **Bulleted list** — one per metric with a goal: `{Metric}: select "{Goal Field}" → target {value}% → direction: {above/below}`
- Instructions: "To set up: Open metric → Edit → Goals → Select field from data → Choose the target column → Set direction."
- **Include only if** any `METRIC_CONFIG` entries have a `goal` key

### Section 6 — Business Preferences (SDM) — Tableau Next only
- **H1:** "Business Preferences (SDM)"
- Copy-paste instructions pointing to: Data 360 → Semantic Model → [SDM name] → AI Optimization → Manage Business Preferences
- Full `#`-prefixed text block with sections:
  - `# COMPANY CONTEXT` — what the data represents
  - `# METRIC DEFINITIONS` — how to interpret each metric name
  - `# DIMENSION GUIDANCE` — which dimensions to use for which question types
  - `# THRESHOLDS AND TARGETS` — numeric boundaries for "good" vs "bad"
  - `# QUESTION INTENT` — how to resolve ambiguous terms without asking the user
  - `# ANSWER STYLE` — "Lead with the answer, then supporting data. Do not open with questions back to the user."
  - `# TIME CONTEXT` — default comparison period

### Section 7 — Close the Loop (only if /close-loop was built)
- **H1:** "Close the Loop"
- Written by `close_loop.py build` (replaces any earlier version) — never hand-write it
- Intro paragraph: the action, why it fits the story, and the trigger
- **H2** per demo step (e.g. The alert lands / Close the loop / Owners act), each with:
  - **"Say:"** (bold) — the talk track: the line the presenter speaks, built from the story (worst segment, leading signal, counter-trend, owner)
  - **"Trigger:"** (bold) — what the presenter does to fire the action
  - **"Result:"** (bold) — what Salesforce / Slack does in response
- Preview it before deploying with `python close_loop.py plan --slug {slug}` (no org or .docx changes)

### Section 8 — Tableau Studio Skills (only if /studio was generated)
- **H1:** "Tableau Studio Skills"
- Written by `studio_skills.py generate` / `custom` (replaces any earlier version). Never hand-write it.
- Intro paragraph: what the skills are, the install command, `/reload-skills`, and the datasource to connect
- **H2** per skill (aio-autobuilder, aio-story, aio-audience, then any custom skills), each with:
  - **"Ask:"** (bold): the quoted example prompts
  - **"Expected response:"** (bold): what the skill does, in terms of this demo's story

### Summary of sections by build type

| Section | Pulse | Tableau Next | CRMA |
|---------|-------|-------------|------|
| 1. Demo Scenario | ✓ | ✓ | ✓ |
| 2. Metrics Reference | ✓ | ✓ | ✓ |
| 3. Demo Click Path / Concierge Prompts | ✓ (Click Path) | ✓ (Concierge) | ✓ (Click Path) |
| 4. Pulse Discover Questions | ✓ | — | — |
| 5. Setting Up Goal Lines | ✓ (if goals) | — | — |
| 6. Business Preferences (SDM) | — | ✓ | — |
| 7. Close the Loop | ✓ (if built) | ✓ (if built) | ✓ (if built) |
| 8. Tableau Studio Skills | ✓ (if generated) | ✓ (if generated) | ✓ (if generated) |

**Label rules — do NOT mix these:**
- **"Action:" / "Audience sees:"** → for UI navigation sections (Demo Click Path). Describes what to click and what the data shows visually.
- **"Ask:" / "Expected response:"** → for AI Q&A sections (Concierge Prompts, Pulse Discover Questions, Tableau Studio Skills). Describes questions asked to an AI and the AI's responses.
- **"Say:" / "Trigger:" / "Result:"** → for the Close the Loop section only. What the presenter says, what fires the follow-up, and what the org does.

## Visualization building (Tableau Next)

**ALWAYS build visualizations and a dashboard for Tableau Next demos.** Never ask the user whether to create them — they are required so that assets appear in the workspace. Without vizzes, the workspace appears empty in the Tableau Next UI and the SDM is only accessible through Data 360 (which the demo audience won't navigate to).

When building Tableau Next visualizations in `/build-demo`, ALWAYS use the template library:

```python
from viz_builder import build_viz_payload
from viz_validator import is_valid, print_results
from dashboard_builder import build_dashboard_payload, format_layout_preview

# Build a viz from template
payload = build_viz_payload(
    template_name="trend_over_time",  # or bar_by_category, stacked_bar, donut, etc.
    viz_name="enrollment_trend",
    viz_label="Enrollment Rate Over Time",
    sdm_api=sdm_api,
    ws_api=ws_api,
    do_api=do_api,
    field_map={"measure": "benefits_enrollment_rate", "date": "date"},
    dim_field_map=dim_field_map,
    measurements=measurements,
    style_overrides=BRAND,  # optional brand colors
)
```

**Available templates:** trend_over_time, multi_series_line, bar_by_category, stacked_bar, horizontal_bar, donut, scatter, heatmap, funnel

**Dashboard UX flow during /build-demo:**
1. Auto-select viz types from METRIC_CONFIG using `recommend_dashboard_vizzes()`
2. Show the plan using `format_layout_preview()` — user sees ASCII grid of metrics + vizzes
3. User approves, edits, or skips
4. Build each viz with `build_viz_payload()` (validation runs automatically)
5. Assemble dashboard with `build_dashboard_payload()`

## Two-pass viz creation (Tableau Next — high fidelity)

For demos requiring pixel-perfect vizzes, use the **two-pass pattern**: MCP creates the structure, REST PATCH applies the styling.

**Pass 1 — MCP `create_visualization`** (slim IR-v2 spec):
- Chart type, fields, shelves (rows/columns), encodings (Color/Size/Detail/Label)
- Sorts (`sortIntent`), filters, reference lines, number formats, mark color
- This gets ~80% of the visual right

**Pass 2 — REST PATCH** for styling the MCP can't set:
```python
import requests
from connections import sf_headers

# GET the viz, modify specific style properties, PATCH back
viz = requests.get(f'{instance}/services/data/v66.0/tableau/visualizations/{viz_id}?minorVersion=12',
    headers=sf_headers(token)).json()

# Example: set dual-axis (F1=Bar, F2=Line)
viz['visualSpecification']['marks']['fields'] = {
    'F1': {'type': 'Bar', 'isAutomatic': False, 'encodings': [], 'stack': {'isAutomatic': True, 'isStacked': True}},
    'F2': {'type': 'Line', 'isAutomatic': False, 'encodings': [], 'stack': {'isAutomatic': True, 'isStacked': False}},
}

# Strip read-only keys before PATCH
STRIP = {'id','createdBy','createdDate','lastModifiedBy','lastModifiedDate','permissions',
    'sourceVersion','templateSource','creationSource','url','isOriginal','semanticModel','useInlineModel'}
def clean(obj):
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items() if k not in STRIP}
    elif isinstance(obj, list):
        return [clean(i) for i in obj]
    return obj

requests.patch(f'{instance}/services/data/v66.0/tableau/visualizations/{viz_id}?minorVersion=12',
    headers=sf_headers(token), json=clean(viz))
```

**What PATCH can set that MCP cannot:**

| Property | Path in viz spec |
|----------|-----------------|
| Dual-axis mark types | `marks.fields.{fk}.type` (Line/Bar per measure) |
| Per-field mark colors | `style.marks.fields.{fk}.color.color` (hex) |
| Continuous color palettes | `style.encodings.fields.{fk}.colors = {type: "Continuous", palette: {start, end}}` |
| Hidden axes | `style.axis.fields.{fk}.isVisible = false` |
| Axis titles | `style.axis.fields.{fk}.titleText` |
| Mark size/line width | `style.marks.panes.size = {type: "Pixel", value: 3}` |
| Mark labels | `style.marks.panes.label.showMarkLabels = true` |
| Fit mode | `style.fit = "Entire"` |
| Reference lines | `visualSpecification.referenceLines.{key}` |

**PATCH gotchas:**
- `negativeValuesFormat: "NegativeSign"` is rejected — omit this field from number formats
- `isOriginal` on `view` is read-only — must strip
- `semanticModel` inside `dataSource` is huge and read-only — must strip
- Always GET → modify → PATCH (never build from scratch — the viz has server-generated fields you must preserve)

## Dashboard assembly (Tableau Next)

**Layout defaults for clean spacing:**
```python
layout = {
    "columnCount": 48, "rowHeight": 20, "maxWidth": 1200,
    "style": {"backgroundColor": "#FFFFFF", "gutterColor": "#F3F3F3", "cellSpacingX": 4, "cellSpacingY": 4}
}
```

**Widget gaps:** leave 2-row gaps between visual sections. Use column gaps (e.g. col 0-23 + col 25-47) instead of col 0-24 + col 24-48 to prevent widgets from touching.

**Metric widgets** can't be added via `create_dashboard` — use `add_widget_to_dashboard` with `semanticModelIdOrName` after creation. Same for text widgets (`textContent` only works on `add_widget_to_dashboard`).

**`edit_visualization` is nearly useless** — only `changeMarkType` works (and it's global, not per-field). Use REST PATCH instead for all viz styling.

## SDM replication (for /transfer-assets)

When cloning an SDM to another workspace or org:

1. **Create SDM with all DOs inline** (`semanticDataObjects` in create payload with `shouldIncludeAllFields: true`)
2. **Read BOTH SDMs** to build complete field apiName mapping — match by `dataObjectFieldName` (the `__c` suffixed DLO field name is stable; auto-generated apiNames are not)
3. **HTML-decode expressions** — `html.unescape()` all expressions from GET before POSTing (API returns `&gt;`, `&#39;`, `&quot;`)
4. **Create in dependency order**: parameters → calc dimensions → calc measurements → metrics → relationships
5. **Translate viz field references** using the DO + field mapping before creating vizzes
6. **Auto-generated apiName suffixes change on SDM recreation** — if an SDM is deleted and recreated, ALL field apiNames get new suffixes (e.g. `FullName1` → `FullName2`). Always read current state, never cache.

## Tableau Dashboard building (Pulse demos — .twb workbooks)

For Pulse demos, optionally publish a Tableau workbook (.twb) alongside the metrics. This uses `twb_builder.py` which generates valid Tableau XML and publishes via `server.workbooks.publish()`.

**How it works:**
- The `.twb` references the already-published datasource via a `class='sqlproxy'` connection (live reference by `content_url`, not an embed)
- Tableau Cloud resolves the connection server-side at render time
- Embedded Pulse metric tiles render live BAN numbers using the `com.tableau.pulse-metric` dashboard extension
- Requires "Allow Tableau-built extensions" enabled in site Settings → Extensions

**Supported chart types:**
- `horizontal_bar` — dimension sorted by measure (who is worst?)
- `bar` — vertical bar chart
- `line` — measure over time (monthly trend)
- `line` + `color_field` — multi-line, one line per dimension value (segment divergence)
- `dual_axis` — two measures on independent Y-axes, bar + line combo (leading indicator relationship)

**Dashboard layout auto-adapts:** 1=full width, 2=side-by-side, 3=2+1, 4=2×2 grid, 5+=3+N rows.

**Critical implementation details:**
- The datasource `content_url` includes a Tableau-appended timestamp — always use `get_datasource_content_url()` to look it up at runtime
- Pulse tile extension URL must be `tableau:/pulse/extension-assets/dashboard-metric/index.html` (not `main.trex`)
- Pulse tile zones must use `type-v2='dashboard-object'`
- The workbook must include a `<referenced-extensions>` manifest section after `</windows>` for Pulse tiles to load
- Instance IDs for tiles must be uppercase hex without hyphens
- Zone-before-zone-style rule (TD-017): child `<zone>` elements must precede `<zone-style>` in every container
- Window/zone/viewpoint lockstep: every worksheet name in a dashboard zone must also appear in `<windows>` and in the dashboard window's `<viewpoints>`
- **Column names MUST use labels (not snake_case field names):** The published `.hyper` datasource uses the original DataFrame column names (e.g. `"30-Day Unplanned Readmission Rate"` not `"30_day_unplanned_readmission_rate"`). All TWB `columns`, `rows_field`, `cols_field`, `color_field`, and sort references must use `mc["label"]` (the display name), not `mc["field"]` (the snake_case API name). Using `mc["field"]` causes "The sort on X is invalid" publish errors.
- **Golden config template:** See `demos/twb_config_template.json` for the reference pattern. Key rule: every field reference in the TWB config must match the `.hyper` column name exactly.

## Credentials & config

All credentials live in `config.json`. Never hardcode credentials in demo scripts. Always call `connections.load_config()` to read them.

The config has two top-level sections:
- `tableau` — server_url, site_name, pat_name, pat_secret
- `salesforce` — sf_login_url, client_id, client_secret, refresh_token, data_cloud_domain, ingestion_connector_name, connector_sf_id, connector_uuid_name

## Auth patterns

**Tableau Cloud (Pulse):**
```python
from connections import get_tableau_token, tableau_headers, tableau_pulse_headers
server, auth_token, site_id = get_tableau_token()
# Always sign out when done: server.auth.sign_out()
```

**Salesforce + Data Cloud (Tableau Next):**
```python
from connections import get_all_tokens, sf_headers, dc_headers
sf_token, sf_instance, dc_token, dc_domain = get_all_tokens()
# SF token for all Semantics/Workspace/Visualization API calls
# DC token only for Bulk Ingest API calls
```

## Key API endpoints

**Tableau Pulse:**
- `POST /api/-/pulse/definitions` — create metric (use `tableau_pulse_headers`)
- `GET /api/-/pulse/definitions/{id}/metrics` — get metric ID (use this for subscriptions, NOT definition ID)
- `POST /api/-/pulse/subscriptions:batchCreate` — subscribe group to metric
- `POST /api/{version}/sites/{site_id}/groups` (XML content-type) — create group

**Data Cloud (v62.0, SF token):**
- `GET/PUT /services/data/v62.0/ssot/connections/{id}/schema`
- `POST /services/data/v62.0/ssot/data-streams`
- `GET /services/data/v62.0/ssot/data-streams/{name}` — poll for `status == "ACTIVE"`

**Semantics (v65.0, SF token):**
- `POST /services/data/v65.0/tableau/workspaces`
- `POST /services/data/v65.0/ssot/semantic/models` — use `"dataspace": "default"` (not `dataspaceName`); SDM ignores `name` field, `apiName` is auto-generated from `label` (e.g. `Engine_Member_CSAT_4213`)
- `POST /services/data/v65.0/ssot/semantic/models/{sdm}/data-objects` — add DLOs with `dataObjectType: "dlo"` (lowercase); DO gets its own `apiName` (e.g. `Member_CSAT_Activity2`)
- `GET /services/data/v65.0/ssot/semantic/models/{sdm}/data-objects/{do}` — returns `semanticMeasurements` (auto-detected) and `semanticDimensions`; DC field names get `__c` suffix
- `PUT /services/data/v65.0/ssot/semantic/models/{sdm}/data-objects/{do}/measurements/{api}` — update aggregation; requires `apiName` + `dataObjectFieldName` in body; use `aggregationType: "Average"/"Sum"` (not `AGGREGATION_AVERAGE`)
- `POST /services/data/v65.0/ssot/semantic/models/{sdm}/relationships` — use `leftSemanticDefinitionApiName`/`rightSemanticDefinitionApiName` (DO apiNames) + `criteria: [{leftSemanticFieldApiName, rightSemanticFieldApiName, joinOperator: "Equals", leftFieldType: "TableField", rightFieldType: "TableField"}]` (semantic field apiNames)
- `POST /services/data/v65.0/semantic-engine/gateway` — query an SDM over REST: `{semanticModelApiName, dataspace: "default", structuredSemanticQuery | structuredMetricQuery}` (same body as the MCP `run_semantic_query` tool). Use it to verify a build without MCP
- `POST /services/data/v65.0/tableau/workspaces/{name}/assets`

**Visualizations + Dashboards (v66.0 + ?minorVersion=12, SF token):**
- `POST /services/data/v66.0/tableau/visualizations?minorVersion=12` — create viz; name/label/dataSource/workspace/fields/visualSpecification/view required
- `GET /services/data/v66.0/tableau/visualizations/{name}?minorVersion=12`
- `DELETE /services/data/v66.0/tableau/visualizations/{name}?minorVersion=12`
- `POST /services/data/v66.0/tableau/dashboards?minorVersion=12` — create dashboard
- `DELETE /services/data/v66.0/tableau/dashboards/{name}`
- Viz `objectName` = DO apiName (e.g. `Member_CSAT_Activity5`), `fieldName` = field without `__c` suffix? No — use `fieldName` as the bare field name; `objectName` from DO apiName
- Dashboard `widgets` must be a dict; `source` must have only `"name"` key (no label/type)

**Bulk Ingest (DC token, dc_domain):**
- `POST https://{dc_domain}/api/v1/ingest/jobs`
- Response key is `"data"` not `"jobs"`. States: Open → UploadComplete → InProgress → JobComplete / Failed
- New schemas take 15-30s to become available to Bulk API after DLO ACTIVE — retry with backoff on 404

## Brand colors (Tableau Next demos)

For real companies, look up brand guidelines and apply brand colors to dashboards and visualizations:

```python
BRAND = {
    "primary":   "#XXXXXX",   # dominant brand color
    "secondary": "#XXXXXX",   # accent
    "chart_bg":  "#FFFFFF",
    "text":      "#2E2E2E",
}
```

- **Dashboard `style.backgroundColor` / `gutterColor`**: use a light tint of the primary. For dark primaries, blend each channel 90% toward 255: `tint_channel = round(channel + (255 - channel) * 0.90)`.
- **Viz `style.shading.backgroundColor`**: `BRAND["chart_bg"]` (usually white)
- **Viz `FONTS` color fields**: `BRAND["text"]`
- If brand colors can't be found, fall back to `#F3F3F3` background and `#2E2E2E` text.

## Data generation rules

- **Grain**: one row per entity (person/account/product) per time period (weekly default, monthly for slower-moving metrics)
- **History**: 24 months back from today
- **Signal ramp**: use the full ramp function with configurable shape — `"accelerating"` is the default (see Signal design rules above for full implementation). The stub below is the minimal version; use the full version in all demos:
  ```python
  def signal_ramp(d, onset=-3, shape="accelerating", duration=3):
      months_from_today = (d.year - TODAY.year) * 12 + (d.month - TODAY.month)
      progress = min(1.0, max(0.0, (months_from_today - onset) / duration))
      return progress ** 2 if shape == "accelerating" else progress
  ```
- **Percentages**: always store as decimals (0.35 not 35)
- **Column names**: business-friendly with spaces and proper caps ("Approval Rate" not "approval_rate")
- **Date shifting (self-healing — both Tableau Next and Pulse)**: all demos use the same self-healing formula that shifts dates relative to the build date and `TODAY()`. The formula logic is identical across platforms — only the syntax differs:
  - **Tableau Next (SDM calculated dimension)**: `DATEADD("day", DATEDIFF("day", #<build_date>#, [DO_apiName].[date_field_apiName]), TODAY())` — uses double quotes, DO-qualified field references. Create via `POST /services/data/v65.0/ssot/semantic/models/{sdm}/calculated-dimensions` with `{apiName, label, expression, dataType: "Date"}`. Point metrics at it using `{"calculatedFieldApiName": "Display_Date"}` (not `tableFieldReference` — calc dims are SDM-level).
  - **Pulse (refresh-based)**: publish the `.hyper` directly (NOT a `.tdsx`). The Pulse metric's `time_dimension` references the raw `{"field": "Date"}` column. Set `use_dynamic_offset: True` via PATCH after creation so Pulse anchors to the most recent data point. To keep dates fresh, run `/refresh-dates` which regenerates data anchored to today and re-publishes the `.hyper` — existing metrics survive the overwrite and pick up fresh data automatically. Calculated fields via `.tdsx` do NOT work on Tableau Cloud (Pulse never indexes `.tdsx` packages — see Known Pitfalls).
  - **Date literal syntax**: `#YYYY-MM-DD#` (hash-delimited) in both platforms. `DATE(year, month, day)` with 3 args does NOT work in SDM expressions (causes "Arguments mismatch").
  - **Result — Tableau Next**: true self-healing — `TODAY()` evaluates at query time, dates always appear current automatically.
  - **Result — Pulse**: dates are correct at build time. Run `/refresh-dates` before a meeting if the demo is more than a week old (~30 seconds). `use_dynamic_offset` ensures Pulse never shows empty/broken data even without a refresh.
  - Save `display_date_api`, `date_field_api`, and `build_date` to the checkpoint.
- **Pulse datasource publish**: use the two-step self-healing pattern from `tdsx_builder.py`: (1) publish `.hyper` with stored `Date` column (indexes in seconds), (2) create metrics, (3) overwrite with `.tdsx` containing calc `Date = DATEADD('day', [Day_Offset], TODAY())`. This eliminates the need for Prep flows or scheduled refreshes. The Pulse metric `time_dimension` references `"Date"` which resolves to the calc field via its `name='[Date]'` attribute in the `.tds`. Publishing a `.tdsx` cold (without the `.hyper`-first step) does NOT work — Pulse cannot index `.tdsx` packages from scratch.
- **`METRIC_CONFIG`**: define all metrics in a single list of dicts with at minimum: `label`, `field`, `agg`, `description`, `why_it_matters`, `singular`, `plural`, `sentiment`, `pulse_agg`, `base_range`. The `description` is the technical definition (what it counts); `why_it_matters` is the customer-facing business reason (what decision it informs, what it signals when it moves). Both fields are used in the docx walkthrough. `sentiment` must be `"up_is_good"` or `"up_is_bad"` (never `"down_is_good"` — legacy values are auto-normalized). `base_range` is a `[min, max]` decimal pair for the metric's realistic starting value BEFORE the signal (e.g. readmission rate `[0.10, 0.16]`, retention rate `[0.80, 0.92]`, churn rate `[0.03, 0.08]`). Without `base_range`, the generator defaults to `[0.55, 0.85]` which produces unrealistic values for many metric types. Optionally include `goal` dict: `{'value': 0.85, 'field': 'Attendance Target', 'name': 'Federal 85% Threshold', 'direction': 'above'}` — if present, add a constant target column to the datasource and document the goal setup in the walkthrough.
- **`dimension_values`**: ALWAYS include in the story config — a dict mapping each dimension name to its list of realistic values (e.g. `"Service Line": ["Cardiac Surgery", "General Surgery", "Medical"]`). Without this, the generator falls back to generic "Service Line 1, 2, 3" placeholders. The dimension name keys must match the `dimensions` list exactly. The generator uses case-insensitive, whitespace-normalized lookup as a fallback, but exact-match is preferred.
- **Pulse goals/thresholds**: the REST API `datasource_goals` field does NOT work programmatically (always returns 400 "Invalid request"). Goals must be set in the Pulse UI. To make this trivial: include constant target columns in the `.hyper` (e.g. `Attendance Target = 0.85`), then document the field-to-metric mapping in the walkthrough with a "Setting Up Goal Lines" section. This takes under 2 minutes in the UI.
- **Surrogate `Record ID`**: for upsert-based bulk ingest, always add a `Record ID` column formatted as `{entity_id}_{date_YYYYMMDD}`. This is the primary key for the ingest stream — without it, daily/weekly rows for the same entity overwrite each other on upsert.

## Metric classification (always classify before writing code)

| Type | Aggregation | Time default | Example |
|------|-------------|--------------|---------|
| Flow | AGGREGATION_SUM | Year to Date | Volume, Revenue, Originations |
| Rate/Average | AGGREGATION_AVERAGE | Last Month | Approval Rate, Retention % |
| Snapped | AGGREGATION_SUM (on snapshot rows) | Last Month | AUM, Pipeline, Headcount |

## Known pitfalls

- Visualizations: **REST PATCH is the only way to set advanced viz styling** — the MCP `edit_visualization` tool only supports `changeMarkType` (and it's global, not per-field). For dual-axis, per-field colors, continuous palettes, hidden axes, mark sizes, etc., use `PATCH /services/data/v66.0/tableau/visualizations/{id}?minorVersion=12` with GET → modify → PATCH pattern. Strip read-only keys: `id`, `createdBy`, `createdDate`, `lastModifiedBy`, `lastModifiedDate`, `permissions`, `sourceVersion`, `templateSource`, `creationSource`, `url`, `isOriginal`, `semanticModel`, `useInlineModel`.
- Visualizations: **fit-to-width tables need the Table layout on v67.0.** A `layout: "Vizql"` table only accepts `style.fit` `"Standard"` or `"Entire"`, and `"Entire"` squeezes every row into the widget. `"RowHeadersWidth"` (fit width) returns 400 "Invalid value for style fit type". It works on `layout: "Table"`, the product Leaderboard shape: `template_deployer._to_table_layout()` converts a table to it, and `deploy_template` POSTs those on `v67.0?minorVersion=14`. v66.0 rejects the Table layout ("setterless property 'groups'"). On v67.0, strip `targetVersion` from a GET before a PATCH ("Unrecognized field"). **A dashboard that holds a Table-layout viz must be POSTed on v67.0 too.** On v66.0 it fails with 500 "Can't display visualization because it uses features…", and the viz itself returns 422 on a v66.0 GET. `deploy_template` and the post-build validator handle both. Verified 2026-11-09: PATCH of a live table, POST of a new one, and a full template dashboard.
- Visualizations: **`negativeValuesFormat: "NegativeSign"` rejected** — the PATCH endpoint rejects this value in `numberFormatInfo`. Omit the field entirely; the engine uses the correct default.
- Visualizations: **MCP BasicViz endpoint not directly accessible** — the `/services/data/v67.0/tableau/visualizations/basic` POST endpoint used internally by MCP returns `METHOD_NOT_ALLOWED` when called directly via REST. Must use the MCP `create_visualization` tool for slim-spec viz creation.
- Visualizations: **Calc field `level` required for MCP viz creation** — model-level calc measures MUST include `level` when a `function` is supplied. `AggregateFunction` for `UserAgg` calcs, `Row` for `Sum`/`Avg`/`CountD`/`Max`/`Min` calcs, `Lod` for LOD calcs, `TableCalc` for table calcs. Calc dimensions used as measures (e.g. with `CountD` function) also need `level: "Row"`. Omitting causes "must include its semantic level" error.
- Visualizations: **`Mdy` date function** in original viz packages maps to `DateTruncMonth` in MCP slim spec.
- Dashboards: **Metric widgets require `add_widget_to_dashboard`** — the `create_dashboard` endpoint does not accept `semanticModelIdOrName` on metric widgets. Create the dashboard with viz widgets inline, then add metric widgets via `add_widget_to_dashboard` which supports `semanticModelIdOrName`.
- Dashboards: **Text widget `textContent` requires `add_widget_to_dashboard`** — the `create_dashboard` endpoint rejects `textContent` on text widgets. Add text widgets after creation.
- Dashboards: **`cellSpacingX/Y: 0` makes widgets touch** — always use `cellSpacingX: 4, cellSpacingY: 4` with `gutterColor: "#F3F3F3"` for readable layouts. Leave 2-row gaps between visual sections and 1-2 column gaps between side-by-side widgets.
- SDM replication: **Auto-generated field apiNames change on SDM recreation** — if an SDM is deleted and recreated with the same DOs, the field apiNames get different numeric suffixes (e.g. `FullName1` → `FullName2`). Never cache field maps across SDM deletions. Always read the CURRENT SDM state via `GET /ssot/semantic/models/{sdm}?includeModelContent=true`.
- SDM replication: **HTML entity encoding in expressions** — expressions returned by the SDM GET API are HTML-encoded (`&gt;` for `>`, `&#39;` for `'`, `&quot;` for `"`). Must call `html.unescape()` before POSTing to create calc fields. Without this, ~90% of calc fields fail with "token recognition error at: '&'".
- SDM replication: **Parameters must be created before calc fields** — calc dimensions/measurements that reference `[Parameters].[param_name]` fail if the parameter doesn't exist yet. Create all parameters first, then calc dims, then calc meas, then metrics, then relationships.
- Pulse: **2026.2 payload validation changes** — `POST /api/-/pulse/definitions` now requires fields that were previously optional and enforces aggregation/format consistency. Missing any of these causes a generic 400 "Invalid request" with no detail. Required fields as of 2026.2: (1) `insights_options` key must be present (can be `{"show_insights": true, "settings": []}`); (2) `comparisons` key must be present (can be `{"comparisons": [{"compare_config": {"comparison": "TIME_COMPARISON_PREVIOUS_PERIOD", "comparison_period_override": []}, "index": "0"}]}`); (3) `AGGREGATION_AVERAGE` requires `is_running_total: false` — combining AVERAGE with `is_running_total: true` returns 400; (4) `NUMBER_FORMAT_TYPE_PERCENTAGE` cannot be used programmatically at all — both POST and PATCH reject it with 400 "Invalid request" regardless of aggregation type (tested with AVERAGE, SUM, and COUNT on us-east-1 and 10ax pods as of 2026.2). Workaround: create metrics with `NUMBER_FORMAT_TYPE_NUMBER`, store values as decimals (0.62 = 62%), then manually change Number Format to "Percentage" in the Pulse UI (Edit → Core Definition → Number format → Percentage). The UI handles the ×100 display automatically. Always set `is_running_total: false` for rate/average metrics and `true` only for flow/sum metrics that accumulate over time.
- Pulse: **Self-healing date pattern (`.hyper` → metrics → `.tdsx` overwrite)** — Pulse does NOT index `.tdsx` packages published cold (from scratch). However, if you first publish a `.hyper` with a stored `Date` column (indexes in seconds), create metrics against it, and THEN overwrite with a `.tdsx` containing a calculated `Date = DATEADD('day', [Day_Offset], TODAY())`, the metrics survive and the calc Date resolves — self-healing forever with no Prep flow or scheduling. The key: metrics must be created BETWEEN the `.hyper` publish and the `.tdsx` overwrite. Use `tdsx_builder.py`: `publish_hyper_for_indexing()` → create metrics → `convert_to_self_healing()`. The `.tds` inside the `.tdsx` must set `name='[Date]'` on the calc column so Pulse resolves `time_dimension.field = "Date"` correctly.
- Pulse: **Default time filter (Month to Date) cannot be changed via API** — the `measurement_period.granularity` field on the metric spec appears settable (putting `GRANULARITY_BY_YEAR` first in `allowed_granularities` causes the API to return `GRANULARITY_BY_YEAR` in the metric's `measurement_period`), but the Pulse UI always defaults to "Month to Date" regardless. This is a UI-level user preference — each user must manually select "Year to Date" in the Filter dropdown on first view. Document this in the walkthrough as a first-time setup step. There is no known API workaround as of 2026.2.
- Pulse: **Comparison period is tied to the filter period** — the `TIME_COMPARISON_PREVIOUS_PERIOD` comparison dynamically changes based on the active filter. With "Month to Date" filter, comparison shows "vs. prior month." With "Year to Date" filter, comparison shows "vs. prior year (same period)." You cannot independently set the comparison period separately from the filter period — they are linked. If you want month-over-month comparison, the filter must be set to Month to Date. If you want year-over-year, filter must be Year to Date.
- Pulse: **new metrics give no AI answers for the first few minutes.** Asking the Brief API right after creating the metrics returned nothing useful for all 6 metrics ("no useful response after 3 attempts"); the same questions answered fine a few minutes later (verified 2026-11-19, Virgin Voyages build). `builder.capture_pulse_insights()` polls the first metric for up to `PULSE_INSIGHT_WAIT` (5 min) before asking the rest; My Demos → **Retry Pulse insights** (`recapture_pulse`) captures them later and rewrites the walkthrough. It signs in with the Tableau PAT, which ends any other session on that PAT, so don't run it during a Pulse build on the same site
- Pulse: **Platform indexing outages** — If metric creation returns 400 "Not Found" or the Pulse catalog returns HTTP 400706 after a datasource is successfully published, the issue is the Tableau Cloud indexing service being degraded on that pod (not a code or data problem). This is a platform-side issue that resolves on its own (typically within hours). Symptoms: datasource shows as Published in the REST API, but Pulse UI shows "Waiting on Tableau Cloud indexing" and the metric creation endpoint cannot find the datasource fields. Guidance to the user: (1) check trust.salesforce.com for platform status; (2) wait and retry — the checkpoint will skip completed phases; (3) confirm indexing recovery by going to Pulse → New Metric → search for the datasource name → if fields appear, indexing is back. Do NOT re-publish the datasource (it's already there) — just retry the metric creation phase once indexing recovers.
- Pulse: `extension_options` are now **required** in the POST create payload on 2026.2+. Include `allowed_dimensions`, `allowed_granularities`, `offset_from_today`, `correlation_candidate_definition_ids`, and `use_dynamic_offset` in the POST. Then PATCH separately to set `use_dynamic_offset: true` (it's accepted in POST but not always persisted). PATCH uses `Content-Type: application/vnd.tableau.metricqueryservice.v1.UpdateDefinitionRequest+json`.
- Pulse: `allowed_dimensions` must be a **flat list of field name strings** — e.g. `["Region", "Program Type", "Vertical"]`. Using objects like `[{"field": "Region"}]` causes 400 "Invalid request" with no detail. The API returns them as strings in GET responses and expects the same format on POST.
- Pulse: Definition creation response wraps everything under a `"definition"` key. The ID is at `resp["definition"]["metadata"]["id"]`. The metric ID is at `resp["definition"]["metrics"][0]["id"]` (no separate GET needed). Parse with: `resp = r.json(); def_id = resp["definition"]["metadata"]["id"]; metric_id = resp["definition"]["metrics"][0]["id"]`. Do NOT use `resp.get("metadata", {}).get("id")` (returns None — there's no top-level `metadata`).
- Pulse: Subscriptions payload changed in 2026.2 — use `{"metric_id": "...", "followers": [{"group_id": "..."}]}` (flat structure). The old `{"subscriptions": [{"follower": {"group_id": "..."}, "metric_id": "..."}]}` wrapper format now returns 400.
- Pulse: Do NOT include `temporality: 'TEMPORALITY_UNSPECIFIED'` in the create payload — it causes 400 "Bad Request" on Tableau Cloud 26.2+. This field is read-only (returned by GET but rejected on POST).
- Pulse: Use metric ID (from `GET /definitions/{id}/metrics`) for subscriptions — NOT definition ID
- Pulse: Granularities must include MONTH + QUARTER + YEAR minimum or slicers won't load
- Pulse: `name` must be top-level in the definition payload, not inside `metadata`
- Data Cloud: DLO status polling must use the **stream name** (e.g. `bi_worldwide_incentive_fact_bi_worldwide_incentive_fact_B79A6FF2`), NOT the DLO name (e.g. `bi_worldwide_incentive_fact_bi_B79A6FF2__dll`). The endpoint `GET /services/data/v62.0/ssot/data-streams/{name}` returns 400 "DataStream found null" when given a DLO name. Save the stream name from creation/discovery and use it for polling. Status is nested under `dataLakeObjectInfo.status`. After reaching ACTIVE, wait an additional 30s before submitting bulk ingest jobs — schema propagation lag can cause 404s even after ACTIVE is reported.
- Data Cloud: Dashboard `widgets` must be a dict, not a list
- Data Cloud: Dashboard page `name` must be a UUID string (`str(uuid.uuid4())`)
- Data Cloud: `"headers": {}` in visualization style causes 400 — omit entirely
- Salesforce External Client App requires scopes: api, sfap_api, cdp_query_api, cdp_ingest_api, refresh_token; must check "Enable Authorization Code and Credentials Flow"; PKCE can be left checked (our OAuth flow supports PKCE via code_challenge/code_verifier). If dashboard creation returns 500 "For input string: null" and the layout format is correct, check whether the token has `wave_api` scope (introspect endpoint) — adding extra scopes to the Connected App can trigger stricter enforcement; re-run the OAuth flow to get a token with the broader scope set
- Semantics: SDM `name` field is ignored — `apiName` is auto-generated from `label`; capture `apiName` from POST response
- Semantics: `dataObjectType` in data-objects POST must be lowercase `"dlo"` (not `"DLO"`)
- Semantics: Relationship payload uses `leftSemanticDefinitionApiName`/`rightSemanticDefinitionApiName` (DO apiName) + a `criteria` list of `{leftSemanticFieldApiName, rightSemanticFieldApiName, joinOperator, leftFieldType: "TableField", rightFieldType: "TableField"}` (semantic field apiNames, no `__c`). Use `leftFieldType: "SemanticField"` when joining on a calc dimension
- Semantics: Measurement PUT requires `aggregationType: "Average"` or `"Sum"` (title case, not `AGGREGATION_AVERAGE`); also requires `apiName` + `dataObjectFieldName` in body
- Semantics: `/calculated-measurements` POST at SDM level requires DO-qualified field references in expressions: `AVG([DO_apiName].[measurement_apiName])` e.g. `AVG([Member_CSAT_Activity7].[csat_score8])` — bare field names, `__c`-suffixed names, and label names all fail with "Missing reference"
- Semantics: Metrics (`_mtc`) require a `_clc` calculated measurement as the `measurementReference.calculatedFieldApiName` — they cannot reference auto-detected measurement apiNames directly; create the `_clc` at SDM level first, then create the metric
- Semantics: Metric `timeDimensionReference` for SDM-level calculated dimensions (like Display Date) must use `{"calculatedFieldApiName": "Display_Date"}` — NOT `{"tableFieldReference": {...}}`. Using tableFieldReference with a calculated dim name causes 400 "Table field with table name (X) and field name (Display_Date) was not found in the model" because calc dims are SDM-level, not DO-level
- Semantics: SDM-level list endpoints use `items` key (not `semanticModels` or `calculatedMeasurements`) — always read `r.json().get('items', [])`
- Semantics: **Top-level `leftFieldApiName`/`rightFieldApiName` are silently ignored on relationships** — the POST returns 201 with `criteria: []`, and the SDM throws "No join criteria found" at query time. This is what made IngestAPI DLO relationships look broken. Posted with `criteria: [{leftSemanticFieldApiName, rightSemanticFieldApiName, ...}]` they keep the join and query correctly (verified IngestAPI DLO ↔ IngestAPI DLO on aio-dev and Kate's org, 2026-11-05; IngestAPI ↔ CRM DLO not retested). Always read the relationship back and delete any with `criteria: []`. Denormalizing into one fact DLO is still the simplest design for `/build-demo`
- Semantics: Relationship `joinType` must be `"Auto"` — explicit types like `"LeftOuter"`, `"LEFT_OUTER"`, or `"Left"` cause 400 "Relationship must have the 'AUTO' join type." Explicit join types are only permitted for relationships within logical views.
- Semantics: CRM standard objects (Account, Contact, etc.) must be added to SDMs with `dataObjectType: "dlo"` and the full DLO name including `__dll` suffix (e.g. `Account_Home__dll`). Using `"dmo"` causes "DMO/CI/DLO does not exist" even when the object is active in the data lake.
- Bulk Ingest: `sourceName` must be the short connector name (e.g. `analytics_builder_demo`), not the UUID name (`analytics_builder_demo_d964ca78_...`)
- Bulk Ingest: API is CSV-based — submit jobs with `Content-Type: application/json`, then PUT batches with `Content-Type: text/csv`, then PATCH to `UploadComplete`. Response from job creation has `"id"` at top level (not nested under `"data"`).
- Bulk Ingest: Only `upsert` and `delete` operations are supported — `insert` causes 400. For daily-grain fact tables where the natural key is non-unique (e.g. `client_id` alone), add a surrogate `record_id` column (`date_clientid`) and use it as the stream PK. Set it as the `isPrimaryKey` field in the stream's `dataLakeFieldInputRepresentations` and insert it as the first column of the fact DataFrame.
- Bulk Ingest: **X-prefix for digit-leading field names** — Data Cloud auto-prepends `X` to schema field names that start with a digit (e.g. `30day_readmission_rate` becomes `X30day_readmission_rate`). CSV upload headers must match the stored schema name exactly. If the CSV header is `30day_readmission_rate` but the schema field is `X30day_readmission_rate`, the column data silently ingests as NULL. Fix: prepend `X` in both `_clean_field_name()` (schema registration) and the CSV column rename before upload: `if clean[0].isdigit(): clean = "X" + clean`.
- Schema registration: PUT payload uses key `"schemas"` (not `"objects"`). Each schema needs `name`, `label`, `schemaType: "IngestApi"`, and fields with `dataType` (not `type`). Field dataType values: `"Text"`, `"Number"`, `"Date"`, `"DateTime"`, `"Boolean"` (DateTime and Boolean verified 2026-11-05; the DLO keeps the types). DateTime CSV values: `2026-10-01T12:00:00.000Z`.
- Schema registration: If the target schema already exists on the connector, skip the PUT entirely. Other schemas on the same connector may contain platform-injected reserved fields (`DataSourceId`, `DataSourceObjectId`) that the API returns in GET but rejects on PUT — stripping them causes "Removing ExternalDataTranField not allowed", keeping them causes "reserved field" validation error.
- Stream creation: requires full nested payload — `connectorInfo.connectorDetails.name` must be the UUID connector name (not short name). Capture `dataLakeObjectInfo.name` from the POST response — it's the auto-generated DLO name (e.g. `trinet_benefits_fact_trinet_ben_D5EE9465__dll`), not the schema name.
- DO creation: POST to `/ssot/semantic/models/{sdm}/data-objects` requires both `dataLakeObjectName` AND `dataObjectName` (set both to the DLO name). Missing `dataObjectName` causes 400.
- Measurement PUT: requires `label` field in the body alongside `apiName`, `dataObjectFieldName`, `aggregationType`. Missing `label` causes 500.
- CLC creation: minimal payload causes 500. Required fields: `apiName`, `label`, `aggregationType: "UserAgg"`, `dataType: "Number"`, `decimalPlace: 4`, `directionality: "Up"`, `displayCategory: "Continuous"`, `expression`, `filters: []`, `isOverrideBase: False`, `isVisible: True`, `level: "AggregateFunction"`, `overriddenProperties: []`, `semanticDataType: "None"`.
- Metric creation: requires `timeDimensionReference.tableFieldReference` with `fieldApiName` (date dimension's auto-generated apiName, e.g. `date1`) and `tableApiName` (DO apiName). Also requires `timeGrains`, `aggregationType: "UserAgg"`. Build `dim_field_map` by iterating `semanticDimensions` — strip `__c` from `dataObjectFieldName` to get the base name key; value is the dimension `apiName`.
- Metric dimensions (drilldown/why): to enable dimension drilldowns on a metric (so Concierge and Tableau Next can answer "why"), set BOTH `additionalDimensions` AND `insightsSettings.insightsDimensionsReferences` to the same list of `{"tableFieldReference": {"fieldApiName": dim_api, "tableApiName": do_api}}` entries. Setting only `insightsDimensionsReferences` causes 400 "Insight dimension is missing from the metric additional dimensions". Both fields are required together.
- Visualizations: `dataSource` must be the SDM apiName (e.g. `TriNet_Benefits_Analytics_8c9`), not the DO apiName. Using DO apiName causes 400 "Semantic object not found".
- Visualizations: `fieldName` in viz fields must use the DO dimension/measurement apiNames from `semanticDimensions`/`semanticMeasurements` (e.g. `date1`, `benefits_enrollment_rate__c`), not raw DC field names. Build a field map from the DO GET response.
- Visualizations: `style.encodings.fields` must have an entry for every measure field (F2, etc.) — an empty `{}` causes 400 "encodings style is required for [field]". Each entry needs `defaults.format.numberFormatInfo` with `decimalPlaces`, `displayUnits`, `includeThousandSeparator`, `negativeValuesFormat`, `prefix`, `suffix`, `type`.
- Visualizations: `fieldName` in fields uses the bare field name (no `__c`); `objectName` is the DO apiName (auto-generated, e.g. `Member_CSAT_Activity5`) — get it from Phase 7 response and pass it through
- Visualizations: `visualSpecification.style` must omit `"headers": {}` — an empty headers object causes 400; only include `headers` if it has actual content
- Dashboard: every widget name referenced in `page_widgets` (layout positions) must have a corresponding entry in `widgets_dict`. Container widgets must be in `widgets_dict` with `type: "container"` and `parameters.widgetStyle`. Missing container entries cause 500 "Cannot invoke EntityObject.getId()".
- Dashboard: each widget dict entry needs `"actions": []` and `"name"` fields alongside `type`, `source`, `parameters`.
- Calculated measurements/metrics at v66.0: `POST /services/data/v66.0/ssot/semantic/models/{sdm}/calculated-measurements` still returns 500 for IngestAPI DLOs; stick with PUT on auto-detected measurements (v65.0 pattern)
- Dashboard pattern: use `widgets` dict + `layouts` array (not `pages` at top level); metric widgets need `source: {name: mtc_api}` (no `type`) + `parameters.metricOption.sdmApiName`; viz widgets need `source: {name: viz_api}` (no `type`); `workspaceIdOrApiName` is the correct field (not `workspace`); adding `type` or `label` inside `source` causes `JSON_PARSER_ERROR`
- Dashboard layouts (REQUIRED fields): the `layouts` array entry MUST include `columnCount: 72`, `maxWidth: 1200`, `rowHeight: 10`, and a `style` object with `backgroundColor`, `gutterColor`, `cellSpacingX: 8`, `cellSpacingY: 8`. Omitting any of these causes 500 "For input string: null". The grid is 72 columns wide (not 36). Minimal working layout: `{"name": "default", "columnCount": 72, "maxWidth": 1200, "rowHeight": 10, "style": {"backgroundColor": "#F3F3F3", "gutterColor": "#F3F3F3", "cellSpacingX": 8, "cellSpacingY": 8}, "pages": [...]}`
- Pulse group creation: parse group ID with explicit `if grp is None` checks — never use `element or fallback` on an XML Element (evaluates element truthiness, returns None silently). Pattern: `grp = root.find(".//{http://tableau.com/api}group"); if grp is None: grp = root.find(".//group")`. Fail loudly if group ID is still None after creation.
- Pulse subscriptions: check and log each `batchCreate` response individually — a 201 with `group_id: null` silently succeeds but does nothing. Always verify group_id is non-null before posting subscriptions.
- Pulse subscriptions: `POST /api/-/pulse/subscriptions:batchCreate` requires standard `Content-Type: application/json` — do NOT reuse `h_pulse` (which has the metric-creation Content-Type). Use a separate header dict `{"x-tableau-auth": token, "Accept": "application/json", "Content-Type": "application/json"}` for all subscription calls. Using the metric-creation Content-Type causes 404.
- Pulse definitions pagination: use `next_page_token` not `page=N` — the Pulse definitions API returns a `next_page_token` field; the `page=N` parameter returns empty results after the first page. Pattern: loop with `params={'page_size': 100, 'page_token': npt}` until `next_page_token` is empty.
- Pulse group cleanup: before creating a new group, delete all existing groups whose name starts with `{Company} |` — same as project/definition cleanup. Use `GET /api/{version}/sites/{site_id}/groups?pageSize=100` (XML), parse with namespace-aware `find`, then `DELETE /groups/{id}` for each match.
- Business preferences (Concierge nouns): after creating all metrics, PUT each one back with `insightsSettings.singularNoun` and `insightsSettings.pluralNoun` filled in. Pattern: GET the metric, update the fields, strip read-only fields (`id`, `createdBy`, `createdDate`, `lastModifiedBy`, `lastModifiedDate`), PUT back to `PUT /services/data/v66.0/ssot/semantic/models/{sdm}/metrics/{api}?minorVersion=12`. Define noun pairs in `METRIC_CONFIG` alongside the other metric fields.
- Field descriptions (AI optimization): every DO measurement and dimension should have a `description` set so Concierge understands what each field means. Include `description` in the measurement PUT payload (same call as `aggregationType`). For dimensions, loop and PUT each one to `PUT /services/data/v65.0/ssot/semantic/models/{sdm}/data-objects/{do}/dimensions/{dim_api}` with `apiName`, `label`, `dataObjectFieldName`, `description`. Required body for dimension PUT: `apiName`, `label`, `dataObjectFieldName`, `description` — missing any causes a 400. Write descriptions from the Concierge's perspective: "Use this field to..." or "This metric represents..." so they read as instructions to the AI.
- Business preferences (SDM-level, Concierge context): the SDM has a free-text "Business Preferences" field (Data 360 → Semantic Model → [SDM] → AI Optimization → Manage Business Preferences) that shapes how Concierge interprets questions. **Now auto-deployed via MCP** in Phase 5b using `update_semantic_model_business_preferences`. Format: one atomic instruction per line, each prefixed with `# `. Up to 30,000 characters. Generate with `generate_business_preferences()` in `builder.py`. Preferences are **intent-driven instructions** — they tell Concierge what to do when it hears business jargon, not what the data contains (field descriptions already cover that). Categories:
  - **Jargon resolution:** `# 'Worst performing' means the highest value for '30-Day Readmission Rate' — higher is worse for this metric.`
  - **Default behaviors:** `# When asked about performance, always include Service Line in the breakdown.`
  - **Metric relationships:** `# When asked 'why' readmission rate is changing, look at Preventable Readmission Rate first — it is the leading indicator.`
  - **Sorting/display:** `# When ranking service lines, sort by 30-Day Readmission Rate descending — worst first.`
  - **Counter-trends:** `# Hospital-Free Days trends opposite to other metrics — use it as the benchmark when asked 'is everything declining'.`
  - **Answer style:** `# Always lead with the answer, then supporting data. Never open with a question back to the user.`
  Do NOT duplicate field descriptions (what a metric measures) — those belong on the measurement/dimension `description` field, not in business preferences. If MCP is not configured, the preferences are still generated and included in the walkthrough HTML with manual paste instructions as a fallback.
- SDM Enhancement phase (Phase 5b): runs after metrics creation, uses MCP to: (1) update all measurement descriptions, labels, aggregations, and sentiment; (2) update all dimension labels and descriptions with story-specific values; (3) hide system fields (cdp_sys_SourceVersion, DataSource, DataSourceObject, record_id, entity_id, KQ_record_id, day_offset); (4) deploy business preferences. Guarded by `cp["sdm_enhanced"]` checkpoint key. Falls back gracefully if MCP is not configured — the REST-based descriptions from Phase 4 still apply.
- Checkpoint/resume: write a `{slug}_checkpoint.json` file in the demo folder after each major phase (CSV, Pulse, Next) completes. On script start, load the checkpoint and skip phases already marked done. This prevents re-ingesting data or re-creating assets when a run is interrupted mid-way.
- Visualizations (VizQL format): `visualSpecification` must use `"layout": "Vizql"` with `columns`/`rows` as field-key arrays (e.g. `["F1"]`, `["F2"]`), NOT an `"encodings"` dict. Required top-level keys: `columns`, `rows`, `forecasts`, `legends`, `measureValues`, `referenceLines`, `marks`, `style`.
- Visualizations `style` required keys: `axis`, `encodings`, `fieldLabels`, `fit`, `fonts`, `headers`, `lines`, `marks`, `referenceLines`, `shading`, `showDataPlaceholder`, `title`. Missing any one causes a 400 "Value required for [key]".
- Visualizations `style.headers`: requires `columns`, `rows` (both `{"mergeRepeatedCells": True, "showIndex": False}`), and `fields` (map of field key → `{"hiddenValues": [], "isVisible": True, "showMissingValues": False}`). Every dimension field that appears in `columns` or as a color grouping dimension (even if it's just in `columns` for grouping) MUST have an entry in `style.headers.fields` — omitting it causes 400 `"headers.fields" style is required for the "[FieldName]" ("[Fkey]") field`.
- Visualizations `style.marks.headers`: use `_marks_headers_style()` pattern: `{"color": {"color": ""}, "isAutomaticSize": True, "label": {"canOverlapLabels": False, "marksToLabel": {"type": "All"}, "showMarkLabels": False}, "range": {"reverse": False}, "size": {"isAutomatic": True, "type": "Pixel", "value": 13}}`.
- Visualizations `marks.panes` (top-level, not in style): `{"encodings": [], "isAutomatic": False, "stack": {"isAutomatic": True, "isStacked": False}, "type": "Line"|"Bar"|"Square"|"Circle"}`. The `style.marks.panes` is a separate object with color/label/range/size — not the chart type. `"isAutomatic": False` is correct here; `True` is only valid on top-level `marks.fields` entries (and those entries also require an `"encodings"` key — but for most charts `marks.fields: {}` empty dict is correct and accepted).
- Visualizations Square (highlight table) and Circle (scatter): both work with `marks.fields: {}` (empty). Use `type: "Square"` for highlight tables and `type: "Circle"` for scatter plots. The `marks.fields` entries with `{"isAutomatic": True/False}` cause 400 `Value required for [stack]` or `Value required for [type]` errors — use the empty dict instead.
- Visualizations color grouping (scatter, multi-line): place the color dimension `F3` in `columns` BEFORE any continuous measure fields — `columns: ["F3", "F1"]`. A dimension cannot come after continuous fields in `columns` or `rows`; doing so causes 400 `"[FieldName]" field can't appear after continuous fields in "columns"`. For multi-line charts where F3 is the line color, use `columns: ["F1", "F3"]` (date first, then the categorical dim) — this is accepted because date is discrete, not continuous.
- Visualizations `style.fonts` format: use `{"actionableHeaders": {"color": "#2E2E2E", "size": 13}, "axisTickLabels": ..., "fieldLabels": ..., "headers": ..., "legendLabels": ..., "markLabels": ..., "marks": ...}`. Do NOT use the docx-style font format (`{"fontName": ..., "fontSize": ..., "isBold": ...}`) — that is only for Google Docs and `.docx` outputs. Using the wrong format causes 400 `Unrecognized field "body"` (or similar).
- Visualizations `marks.headers` (in `visualSpecification.marks`, NOT `style.marks`): the `type` field must always be `"Text"` — never `"Line"` or `"Bar"`. The chart type belongs only in `marks.panes.type`. Using `"Line"` or `"Bar"` in `marks.headers.type` causes 400 `Invalid value for mark type of the visualization header`.
- Dashboard `page_widgets` layout array: use lowercase `colspan`/`rowspan` and `name` (not `columnSpan`/`rowSpan`/`widgetName`). The correct shape is `{"name": "widget_key", "row": 0, "column": 0, "rowspan": 15, "colspan": 36}`. Using camelCase keys causes 400 `Unrecognized field "widgetName"`.
- Visualizations `style.lines`: must use explicit keys (e.g. `axisLine`, `fieldLabelDividerLine`, etc.) — `{"referenceLines": {}}` is not valid here; use `{}` or the `LINES` dict pattern.
- Visualizations `legends`: required at top level of `visualSpecification`; use `{}` when no color dimension, or `{"F3": {"isVisible": True, "position": "Right", "title": {"isVisible": True}}}` when a color field is present.
- Retry cleanup: apply the same pattern to ALL phases that create assets (workspace/SDM in phase4, vizzes/dashboard in phase6). Track every created asset in `cp["all_ws_apis"]`, `cp["all_sdm_apis"]`, `cp["all_viz_apis"]`, `cp["all_dash_apis"]`. At the start of each phase (when not skipped), DELETE everything in those lists, reset to `[]`, clear related `cp` keys (ws_api, sdm_api, do_api, etc.), save checkpoint, then create fresh. Append each new asset immediately after creation and save checkpoint. Never clear these lists when resetting a phase — they must survive across retries.
- Asset ownership: only DELETE assets whose names appear in the checkpoint tracking lists. If asked to delete something not in those lists, always confirm with the user first.
- Dashboard filters: the 400 `Unrecognized field "filterType"` comes from the wrong parameter shape, not from filters being unsupported. The accepted shape (used by `template_deployer.py`) is top-level `label` + `parameters: {viewType, isLabelHidden, filterOption: {objectName, fieldName, dataType, selectionType}, widgetStyle}`. **But a filter with `source: {"name": sdm_api}` only renders without filtering anything** — status `DataSourceError`, fields redacted to `ACCESS_DENIED_*`. Per the Tableau vibe-coding starter kit (`tcufrogger/tableau-vibe-coding-workshop-starter-kit`, `platform-gotchas.md`), live filtering needs: (1) `source: {"id": sdm_id, "name": sdm_api}`; (2) each viz/metric widget subscribing with `receiveFilterSource: {"filterMode": "exclude", "widgetIds": ["filter_1", ...]}` (`"all"` + `publishers` breaks metric widgets with "Spec not found in bundle"); (3) dashboard POST on `v67.0` with `minorVersion>=6` — on v66.0 `receiveFilterSource` is rejected, which is why `_strip_readonly` strips it. **Not yet verified on an AIO org** — test before changing the template deployer, then update this entry.
- Template deployer (Z Layout): the template has 5 viz widget slots but only 4 viz definitions. `visualization_4` has no source — `prepare_viz_payloads()` auto-generates `Detail_Bar_2` by cloning `Horizontal_Bar` with `team1` (dim[0]). The field_map remaps it to the target dim. If the 3rd detail slot is still empty after deploy, check that `Detail_Bar_2` was created and wired.
- Template deployer (text widgets): `label_map` is applied to viz payloads only by default. Dashboard text widgets (`text_1` through `text_8`) need explicit handling in `prepare_dashboard_payload()` — use the `label_map` and `detail_headers` parameters. Without this, "Section Subheader" and "Metric by system_source" appear as raw template text.
- Template deployer (slot order): **fill template slots in story order, never SDM order.** The data generator puts the signal on `DIMENSIONS[0]`, so `team1` (the trend line's color) must map to it; SDM order made every trend line flat. Never "fix" a flat trend by hard-coding per-segment values into a `_clc` (`CASE`/`IF` on a dimension) — the calc then disagrees with the data. Pass `percent_fields` (from `viz_templates.is_percent_metric`) and `donut_as_bar=True` unless the breakdown metric is a Sum. An Average metric isn't automatically a percent — Days Until Renewal formatted as Percentage reads "3000%"; set `unit` in `METRIC_CONFIG`. Remove dashboard widgets only with `template_deployer.remove_widget()`.
- Template deployer (captured templates): **Executive Summary and Trend & Breakdown (formerly Pharma Analytics) were captured from customer demos** (their vizzes referenced that demo's own object, fields, metrics and logo; Trend & Breakdown's KPI tiles were static text with the source's numbers). The packages now hold only neutral `visualizations` + `dashboard` (fields `measure_1`, `dim_1`, `date_1`, object `Source_Fact`). They deploy through `AVAILABLE_TEMPLATES[...]["roles"]`: each source field is a date, measure N or dimension N and becomes the demo's `Display_Date`, Nth `_clc` (UserAgg, no objectName) or Nth dimension; static KPI text becomes metric tiles; logos are removed and a 24px left-aligned title fills the band above the KPIs (`roles["title"]`); titles are written from the mapped fields; posted on v67.0 / minorVersion 14 (the captures carry `textDirection`, which v66.0 rejects). A new captured template needs a `roles` block, or it fails. A template that fails no longer falls back silently: the build sets `cp["template_warning"]`, warns in the log and final message, and notes it in the walkthrough. Z/F vizzes are matched by role with F's numeric suffix ignored (`Donut_Chart1` -> `Donut_Chart`; `Detail_Bar_2` is its own role).
- Template deployer (Display_Date): the Trend_Line viz references `Display_Date` (SDM calc dim) with no `objectName`. If the target SDM's calc dim has a different apiName, add `field_map["Display_Date"] = cp["display_date_api"]`. Without this mapping, the trend line renders empty (axes visible but no data).
- Template deployer (viz titles): template viz labels are generic ("Trend Line", "Donut Chart"). Add entries like `label_map["Trend Line"] = f"{primary_metric} Over Time"` to set meaningful titles. The label_map substitution in `prepare_viz_payloads()` catches these.
- Data generation: **always use `dimension_values` from the story config** — `generate_data()` reads `story_config.get("dimension_values", {})` first, then falls back to pattern-matching dim names. Without this, dimensions like "Service Line" or "Facility Type" produce generic placeholders ("Service Line 1", "Service Line 2") instead of realistic values from the research phase.
- Data generation: **mandatory quality gates** — every build MUST call `validate_dimension_values(DIMENSION_VALUES, DIMENSIONS)` before generating rows and `validate_dataframe(df, DIMENSIONS)` after. Both are in `data_validator.py`. The pre-check catches missing/empty/generic `DIMENSION_VALUES`; the post-check scans the DataFrame for the `{DimName}_N` pattern. If either fails, the build stops with an error. Generic dimension values (Service_Tier 1, Client_Segment 2, etc.) are never acceptable — they defeat the purpose of a tailored demo.
- Pulse goals/thresholds: the `datasource_goals` field in `POST /api/-/pulse/definitions` does NOT accept any non-empty payload — tested with `basic_specification`, `threshold_basic_specification`, and minimal `name`+`benchmark_sentiment_type` — all return 400 "Invalid request". PATCH/PUT on existing definitions also fails. Goals must be set in the Tableau Cloud Pulse UI (metric → Edit → Goals → select field from data). Workaround: include constant target columns in the datasource (e.g. `Attendance Target = 0.85`) and document the setup in the walkthrough.
- Pulse Insights API (BAN + Brief): every Pulse demo should include a post-build phase that calls the Pulse Insights API to capture live AI summaries and append them to the `.docx` walkthrough as a "Live Insights" section. Key patterns:
  - **Endpoint**: `POST /api/-/pulse/insights/ban` (Big Ass Number) and `POST /api/-/pulse/insights/brief` (AI conversational)
  - **Content-Type**: MUST use the vendor MIME type — `application/vnd.tableau.pulse.insightsservice.v1.GenerateInsightBundleBANRequest+json` for BAN, `application/vnd.tableau.pulse.embeddingsservice.v1.GenerateInsightBriefRequest+json` for brief. Using `application/json` returns `validation_code: 400952 / Bad Request`.
  - **`now` field**: MUST be date-only `YYYY-MM-DD` (e.g. `date.today().isoformat()`). A full ISO timestamp with time component (e.g. `2026-05-23T10:00:00Z`) causes `validation_code: 400952 / Bad Request`.
  - **brief action_type**: Use `"ACTION_TYPE_SUMMARIZE"` with `"role": "ROLE_USER"`. `ACTION_TYPE_QUESTION` returns "Invalid request".
  - **Payload structure**: BAN uses `{"bundle_request": {"version": 1, "options": {...}, "input": {"metadata": ..., "metric": {...}}}}`. Brief uses `{"language": "LANGUAGE_EN_US", "locale": "LOCALE_EN_US", "now": ..., "messages": [{"content": ..., "action_type": "ACTION_TYPE_SUMMARIZE", "role": "ROLE_USER", "metric_group_context": [ctx], "metric_group_context_resolved": false}]}`.
  - **`language` and `locale` fields**: MUST use enum format — `"LANGUAGE_EN_US"` and `"LOCALE_EN_US"` (not `"en"` or `"en_US"`). Plain string values cause 400 "Invalid request" with no detail.
  - **metric context structure (CRITICAL)**: The `metric_group_context` array entries MUST use a nested `metadata` + `metric` wrapper — NOT flat keys. Build from live definition GET (`/api/-/pulse/definitions/{def_id}`) and metric GET (`/api/-/pulse/definitions/{def_id}/metrics`). Pattern:
    ```python
    metric_context = {
        "metadata": {
            "definition_id": def_id,
            "metric_id": metric_id,
            "name": f"{COMPANY} — {metric_label}",
            "tags": []
        },
        "metric": {
            "definition":           d.get("specification", {}),
            "extension_options":    d.get("extension_options", {}),
            "metric_specification": m.get("specification", {}),
            "representation_options": d.get("representation_options", {}),
        }
    }
    ```
    Using flat keys (e.g. `{"definition": ..., "extension_options": ..., "metric_specification": ...}` without the `metadata`/`metric` wrapper) causes 400 "Invalid request" with no detail. The GET headers for fetching definition/metric data should use standard `{"x-tableau-auth": token, "Accept": "application/json"}` — NOT the Pulse vendor Content-Type.
  - **Brief response**: Success returns 201 with `{"markup": "..."}`. The `markup` field contains HTML spans (`<span data-type="metric">...</span>`), bold markers (`**...**`), markdown headers, and reference links (`[[1]](uuid|metric_id)`). Strip these for clean text: `re.sub(r'<span[^>]*>(.*?)</span>', r'\1', markup)` then `re.sub(r'\[\[\d+\]\]\([^)]+\)', '', text)` then `re.sub(r'\*\*', '', text)`.
  - **Save def_ids**: During Pulse metric creation, save both `pulse_metric_ids` AND `pulse_def_ids` to the checkpoint so the insights phase can look them up.
  - **generativeAiPulse**: The REST API GET on the site may incorrectly return `False` for this flag even when it's enabled via the Tableau Cloud UI. If all insight endpoints return 400 "Bad Request" with `validation_code: 400952`, ask the user to enable Pulse AI in Tableau Cloud Settings → AI Features. The `pulsePremiumInsightsEnabled: true` and `pulsePremiumGAIEnabled: true` flags in `siteSettings` are the authoritative indicator.
- Concierge (MCP `analyze_data`): **errors come back as `isError: true` with a JSON *list* of `{errorCode, message}`**, not an `answer`. A 404 from `/v1/analyze-semantic-data` means Concierge isn't on for the org (e.g. Tableau Next was enabled after the build). The assets still work. Once it's on, use My Demos → Retry Concierge or `python3 web-ui/builder.py concierge <slug>` to capture the answers.
- Close the loop: **Flow API names can't contain `__` or end in `_`** — Salesforce reserves double underscores for namespaces and custom-object suffixes, and a deploy fails on them. Slugs like `barrett_distribution_demand_forecasting`, truncated to 28 characters, end in `_` and then gain `__Followup`. `close_loop.flow_names()` strips any trailing `_` after truncating. Never build Flow names by hand.
- Close the loop: **`slackPostMessage` can be usable in Flows while missing from `/actions/standard`.** In some orgs (e.g. Slack demo-bundle orgs), `GET /actions/standard/slackPostMessage` returns 404 "Invalid Action Type", yet an Active Flow using it deploys fine. `preflight()` falls back to a check-only deploy of a probe Flow (`_slack_action_deployable`) and then uses `SLACK_FLOW_INPUTS`. All four inputs are required: `slackAppIdForToken` (an `A…` app ID, not the Slack `E…` Enterprise ID in `Slack__mdt`), `slackWorkspaceIdForToken` (a `T…` team ID), `slackConversationId` (`C…`), `slackMessage`. The fastest way to find the right app and workspace IDs is an existing Flow built in Flow Builder: `SELECT Id FROM Flow WHERE Status='Active'` via Tooling, then read `Metadata.actionCalls[].inputParameters` where `actionType` contains `slack`. Draft Flows skip input validation, so always probe with `<status>Active</status>`.
- Close the loop: **Callouts can't share a transaction with the record DML.** The Slack post (`slackPostMessage`) is a callout, so it can't run in the same synchronous transaction that created the Tasks/Case/Campaign. That's why the Notify Flow is record-triggered on an `AsyncAfterCommit` scheduled path and isn't a step inside the follow-up Flow. Keep the follow-up Flow DML-only.
- CRM upsert: **A new External ID field gets no field-level security for the running user.** The Tooling API creates `Account.Demo_External_ID__c`, but describe hides it and `PATCH /composite/sobjects/Account/Demo_External_ID__c` returns 404 forever (no amount of propagation wait helps). `ensure_external_id_field()` now calls `grant_field_access()`, which creates and assigns the `AIO_Demo_Field_Access` permission set with read/edit on the field. It also detects a field that exists in Tooling but is hidden from describe, and grants access instead of re-creating it.
- Semantics: **`OutlierDetection` and `RecordLevelTable` insight types need an identifying dimension.** Enabling either on a metric's `insightsSettings.insightTypes` causes 400 "You must define an identifying dimension when the RecordLevelTable or OutlierDetection insight types are enabled." Leave both out of the insight types list.
- Semantics: **Dimension `description` has a length limit (~200 chars after HTML encoding).** The API double-encodes `&` as `&amp;amp;` before checking, so a description with ampersands overflows sooner than its raw length suggests. The PUT returns 400 "data value too large". Keep dimension descriptions short and avoid `&`.
- Workspace share: **`{"shareWith": "ALL_USERS", "accessLevel": "View"}` is rejected** with 400 `Unrecognized field "shareWith"` on `/tableau/records/{ws}/shares`. GET on that endpoint needs the workspace record ID (`1Dy…`, from `GET /tableau/workspaces/{api}`), not its apiName. The working POST schema isn't known yet; share in the UI (Share → All Internal Users → View) until it's found.
- Close the loop: **Pin the story with `cp["story"]` when the analysis picks the wrong drill path.** `analyze_story()` takes the single worst segment across all text columns, so a dimension that tracks the intended one (e.g. Account Size vs Location Count Band) can take over the talk track, and `metrics[1:4]` can name a lagging metric as the "leading signal". Set `story.dimensions` (leave out the duplicate dimension) and `story.supporting_metrics` (labels, leading indicator first) in the demo's docs phase.
- Studio: **Run `/studio` after `/close-loop`, or re-run it.** `demo-story.md` gets its Close the Loop section only if `{slug}_close_loop_payload.json` exists at generate time. Installed copies in Tableau Studio don't update either, so re-run `install` (then `/reload-skills`) after regenerating.
- Studio: **Self-healing `.tdsx` has no stored Date.** Its Date is a calc on `Day_Offset`, so the extract only has `Day_Offset`. `studio_skills.py` rebuilds `Date` from `Day_Offset` when importing a `.hyper`/`.tdsx`/published datasource. Outside sources without a date column need `--set date_field=...`.
- Studio: **Outside data has no `METRIC_CONFIG`.** `analyze_story` falls back to the first numeric column, which is often a count. Always confirm `primary_metric` and `entity_field` with `--set` for CSV/.hyper/datasource sources.
- CRM Analytics dashboards: **update in place, never re-POST.** A POST with an existing label auto-suffixes the developer name (`X1`), and nav `link` widgets (which resolve by developer name) keep landing on the stale copy. Use `crma_dashboard_builder.upsert_dashboard()`: it PATCHes `/wave/dashboards/{id}` (PUT returns 405) when the checkpoint has the dashboard's ID. Full detail in `CRMA_BUILD_PLAYBOOK.md` §3.
- CRM Analytics dashboards: **crash list** (from `CRMA_BUILD_PLAYBOOK.md` §4, seen on one org, so treat as defensive rules): `visualizationType: "time"` white-screens with filters + charts, so use `line` grouped by `<date>_Year`/`_Month`. `"donut"` silently renders as a bar: use `"pie"` + `parameters.inner: 0.6`. A 3rd `listselector` on a heavy page white-screens it, so use `pillbox` past 2. Never nest a `container` inside another container's area. Unknown keys on a `number` widget white-screen it. Table `conditionalFormatting` is UI-only (POST returns 400).
- CRM Analytics dashboards: **re-posting an exported dashboard JSON.** Save it on `v66.0/wave/dashboards` or later: v62.0 rejects the export's `widgetStyle.tooltipStyle` ("Unrecognized field"). Drop a table widget's `headerProperties` and null `evenRowColor`/`oddRowColor` ("setterless property 'headerProperties'"). Bindings work in rich-text run colours and in a layout widget's `widgetStyle.backgroundColor`, so a delta pill can turn red or green per record. SAQL date filters (`date('X_Year', ...) in [...]`) must come before any `foreach` that drops those fields, and `group by all` on zero rows returns no row, so anchor KPIs with `cogroup <one-row account stream> by all left, q by all` and `coalesce`. `revintel/account360.py` follows all of this (verified 2026-11-30, Tableau Next & Slack org)
- CRM Analytics API shapes: one R3 recipe Formula node defines exactly **one** field. SAQL has no `sum(case when …)`, so add 0/1 flag fields and `sum` those. GET returns step queries HTML-encoded, so `html.unescape()` them before `json.loads`. Lenses take `{datasets:[{id}], folder, label, name, visualizationType, state:{steps, widgets, layouts}}`, the step key must be its type (`"saql"`) and the widget key `<stepId>_chart`. A custom LWC widget is `{"type":"component","parameters":{"step", "source":{"name","type":"lightningComponent"}, "attributes":{…}}}` with LWC target `analytics__Dashboard`.
- Claude Code: **auto mode's classifier blocks commands that write to a shared org** (`revintel ... roll|add --apply`, `refresh`), even when the user has said yes in chat; only a permission rule allows them. `/update-rev-intel` carries `allowed-tools` in its header for `roll`, `add` and `refresh` on any demo folder, so those work for every SE with no setup; `reset`, `apply` and `team` stay unapproved on purpose. Don't share permission rules through `.claude/settings.json`: SEs keep personal MCP config (with tokens) there and the launcher's `git reset --hard` would overwrite it. Never put `--apply` in a test command to check a guard; read the code or mock instead.
- Revenue Intelligence: **a loaded demo has no week-over-week movement, and re-loading can't fix it.** Revenue Insights' "last 7 days" deltas and its Opportunity Changes tabs read OpportunityHistory, which only *edits* create (inserts can't be back-dated). A fresh load shows one huge jump (e.g. "+428% last 7 days") and then goes flat, and nothing closes after the load date. Use `revintel roll` and `revintel add` before a demo (edit stages, close dates, line-item prices, log activity; add new expansion deals), then `refresh`. `Opportunity.Amount` is read-only once an opportunity has products, so amount changes go through `OpportunityLineItem.UnitPrice`. RI's "No Activity" counts activity on the *opportunity* (`WhatId`), not the account.
- CRM Analytics (Revenue Intelligence / EAM): **Never upload CSVs over CRMA datasets to update demo data.** An upload replaces the schema (dotted field names like `Product.Family` become `Product_Family`) and breaks the dataset's row-level security predicate, so every query fails. Edit the CRM records, then run Data Sync and the recipes. A recipe can show "refreshed today" and still hold old data if an upstream recipe didn't run first — use `crma_refresh.py` to run the chain in order.
- CRM Analytics: **EAM record-type filters are install-wizard answers.** Einstein Account Management's Opportunity and Account record-type filters (`OpptyRecordType`, `AcctRecordType` in the app's `templateValues`) decide which deals count toward Pipeline / Win Rate / YTD and which accounts are listed. A record type added after install (e.g. `Renewal`) is silently excluded. Fix with the app's **Reconfigure** wizard — not by editing the recipe (Reconfigure reverts it) and not by reinstalling.
- CRM Analytics: **Revenue Insights uses role-based forecast types only.** Territory forecast types don't reach its datasets. Its team view lists the forecast managers of the selected user's child roles, so the role hierarchy (and `UserRole.ForecastUserId`) decides who appears. Other demos' opportunities owned by the same users inflate attainment — reassign them.
- Revenue Intelligence screenshots: **the demo users need CRMA access before login-as shows anything.** `revintel <demo> screenshots` logs in as the rep and the leader. Without the access below, the rep got "Resource Not Found" and the leader "Not Permitted": the `RevenueIntelligencePsl` license plus the `RevenueIntelligenceUser` permission set (the SDO's `SDO_CRMA_RevenueInsights_PSG` alone isn't enough), `EinsteinAnalyticsPlusPsl`, and view access to every app holding a dataset the dashboard reads. EAM's components read `Account2`/`Opportunity2`/`Product2`/… from the "Customer Insights 2" app, so sharing only the EAM app shows "Unable to open the Account Health & Upside Signals". The Command Center has no opportunity list (the deals sit behind the Highlights "View" buttons), so step 3's shot is the deal's record page. Dashboard labels come back HTML-encoded (`&amp;`). Verified 2026-11-25, Tab Next & Slack org
- Forecasting: **A territory's forecast manager must already be assigned to that territory and forecast-enabled** before `Territory2.ForecastUserId` can be set ("Can't add or change the forecast manager").
- Metadata: **Opportunity business processes reject `<default>` on values** — deploy `businessProcesses` values with `<fullName>` only ("Cannot specify a default on: Opportunity").
- Demo orgs: **Check for scheduled demo-refresh Apex before loading data.** Jobs like `SalesInsightsRefresh` (CronTrigger "Sales Insights Weekly Refresh") create, advance, close and re-date opportunities org-wide and create quotas for a fixed user list. Exclude demo records (e.g. `Demo_External_ID__c != null`) or pause the job.
- sf CLI: **a POST with no body fails** ("No 'mode' found in 'body' entry") — pass `-b '{}'`. Start a CRMA Data Sync with `POST /wave/dataConnectors/{id}/ingest` and body `{}`, and check for "Sync request was sent". Bulk CSVs need LF line endings; `sf data update bulk` reports `processedRecords`/`failedRecords` (other bulk commands use `numberRecords*`). macOS has no `timeout` command.
- Org setup: **AIO needs two External Client Apps — they can't be combined.** The MCP endpoint only accepts named-user JWT access tokens (`isNamedUserJwtEnabled=true`); REST, Semantics and the Data Cloud `a360/token` exchange reject them (401). `org_bootstrap.APPS` holds both definitions; never hand-build ECA XML.
- Org setup: **ECAs deploy from a Salesforce CLI session, and the consumer key can be read back.** Retrieving `ExtlClntAppGlobalOauthSettings:{name}_glbloauth` returns `<consumerKey>`. With `isConsumerSecretOptional=true` + PKCE, AIO needs no secret. Hand-made apps often require a secret (the MCP one especially, which fails with `invalid client credentials`); `deploy_apps` reports those as `needs_update`. Updating redeploys with the existing `<consumerKey>` so the key never changes.
- Org setup: **A new ECA takes ~20s–4 min to go live, and login servers pick it up one at a time.** The authorize endpoint returns 400 (`invalid_client_id`) until then and 302 after. login.salesforce.com flips between 400 and 302 for minutes after the org's My Domain is stable, so `wait_until_active` polls My Domain until it sees 30 consecutive 302s, and bootstrapped profiles use My Domain as `sf_login_url`. Salesforce shows `invalid_client_id` on its own page (no callback), so `oauth_flow` can only report it as a timeout.
- Org setup: **With refresh-token rotation on, a refresh invalidates the earlier access token.** Always use the access token from the latest token response (`connections.get_sf_token` does).
- Org setup: **Create the Ingest API connector with `POST /services/data/v62.0/ssot/connections` `{"label", "name", "connectorType": "IngestApi"}`.** It comes back `CONNECTED` with its UUID name and ID. `"INGEST_API"` is wrong, and deploying `DataConnectorIngestApi` metadata only creates the definition (no connection, no `DataSource`). Bulk Ingest `sourceName` is the UUID name minus the UUID suffix (`org_bootstrap.connector_short_name`).
- Semantics: **Custom-SQL logical views need v66.0** — `POST /ssot/semantic/models/{sdm}/logical-views` on v65.0 ignores `customSQLV2` / `semanticViewTypeEnum: "CustomSQL"` and creates an empty `HardJoin` view (201, no error). On v66.0 the same payload creates the custom-SQL view and its inner data object (`dataObjectType: "CustomSQL"`). Union logical views (`semanticUnions` over DLOs) also work on v66.0. Post all semantic-layer objects on v66.0.
- Semantics: **"Problem deserializing 'setterless' property 'X': get method returned null"** — the payload includes a read-only list property (seen with `dataDefinedGoals` on metrics, `semanticCalculatedDimensions` on logical views at v65.0). Omit the key entirely; sending `[]` still fails. Captured/GET payloads include these keys, so strip them before re-posting.
- Dashboards: **REST POST at v67.0 `?minorVersion=14` accepts every widget type inline** — text with `dynamicTokens`, metric tiles (`parameters.metricOption.sdmApiName`/`sdmId`), filters, parameters, summary, buttons and containers. A 219-widget, 9-page dashboard posted in one call (verified 2026-11-05). The "use `add_widget_to_dashboard`" entries above apply to the MCP `create_dashboard` tool. **The POST doesn't validate references**: a metric tile for a metric that doesn't exist is accepted and reads back `status: "DataSourceError"`. Create metrics first, then GET the dashboard and require every widget and token `status: "Ok"`.
- Semantics: **Explicit DO and field apiNames are kept on SDM create** — with `shouldIncludeAllFields: false` and explicit `semanticDimensions`/`semanticMeasurements` (each with `apiName` + `dataObjectFieldName`), the SDM keeps the names you give it (e.g. `Opportunity`, `OwnerUser`), so calc expressions copied from another SDM work unchanged. Auto-generated names (with `1`, `2` suffixes) only appear when the SDM picks the names itself.
- Semantics: **Copying DMO-based data objects onto DLOs: drop `standardDataObjectName`, keep `tableType`.** A DO that keeps `standardDataObjectName` (e.g. `AccountDmo`) fails SDM create with "DataObjectName conflict … does not match resolved DMO name". But `tableType: "Shared"` must stay: it marks dimension tables (Account, User, …) that several fact tables join to. Without it the second fact's join to the same table fails with "Cyclic relationship detected". `tableType` is fixed at DO creation, so a wrong value means recreating the SDM.
- Semantics: **String comparisons in calcs are case-sensitive.** `[Obj].[Flag] = 'False'` doesn't match a stored `false` (verified 2026-11-05). Store flags in the case the calcs compare against, or wrap both sides in `UPPER()`.
- Transfer assets: **match target data by schema name, and read the SDM name from the deploy steps.** DLO names embed the connector name, which differs between orgs (`analytics_builder_demo_…` vs `analytics_builder_…`), so prefix matching never finds the target copy; streams end in `_{schema}_{HASH}`. The Package & Deploy status returns `workspace_api_name` but not the SDM: it's only in the step `"Semantic Model 'X' created"`, and without it each later dashboard creates its own workspace + SDM. `transfer_assets.py` handles both, so don't hand-roll the transfer.
- Launcher: **never start the launcher shell with an AppleScript `do script`.** On macOS 27 a shell Terminal starts for `do script` is held to the calling app's privacy permissions: AIO Builder.app has none, so everything in the install folder returned "Operation not permitted" (`bash: install_sf_cli.sh`, `arch: realpath failed on .venv/bin/python`) even with Terminal's Desktop access on, and the venv check then wiped and half-rebuilt `.venv`. `open -a Terminal <script>` runs under Terminal's permissions (verified 2026-11-16, macOS 27.2.1). An "Operation not permitted" from the launcher is a permissions problem, not a broken venv
- Story generation: **the `signal_plan` is checked against the story before it reaches the page.** Claude can write prose and a plan that name a segment the story's own `dimension_values` don't contain (live: culprit Region "West" with values Washington State / Oregon / Northern California / Alaska). The verifier then reports `Culprit "West" is not a value of Region in the data`, can't fix it by redrawing, and the build runs with no usable plan. `ensure_valid_signal_plan()` (in `generate_story`) fixes case/spacing itself, asks Claude to correct the plan once (`_plan_fix_prompt`), and otherwise raises an error the Story step shows. `signal_plan_problems(story)` lists what is wrong. A dimension whose values were dropped as generic isn't checked
- Data Cloud: **a connector schema is matched by its fields, not just its name.** A rebuild of the same demo with different metrics or dimensions used to log `Schema '{slug}' already exists — reusing`, and the SDM came up with the old fields ("No measurement found", vizzes titled with old dimensions, "SDM query returned 0 rows"). `pick_schema_name()` reuses `{slug}` only when its fields are this build's; otherwise it registers `{slug}_{6-char hash of the field list}` (same fields = same name, so a retry reuses it). Never edit an existing schema (reserved-field rules above). The checkpoint stores `schema_name` and `schema_fields_sig`; a resumed build whose story changed resets and rebuilds. Deleting a demo removes its stream and DLO but not the connector schema entry, which the API can't remove; it's harmless and is reused if the same story is built again
- Web UI Build page: **send the generated story whole.** `startBuild()` rebuilt `story_config` field by field and dropped `signal_plan`, so every build from the page ran with a random culprit, skipped the signal verifier (no "Signal check" line in the log) and the walkthrough named a different segment than the data. The payload now starts from `{...storyConfig}` and overrides only what the page edits. When a new key is added to the generated story, nothing on the page needs to change; `tests/test_live_findings.py` checks it
- CRM actionability: **Account external IDs are per demo.** Entity IDs restart at `E-0001` in every build, so used bare as `Demo_External_ID__c` a second demo in the same org upserted onto the first demo's Accounts and re-skinned them. Always build the ID with `crm_upserter.demo_external_id(slug, entity_id)`. Checkpoints from scoped builds carry `crm_ids_scoped: true`; only those builds' Accounts are deleted with the demo
- Tableau Next build: **anything that reads the data waits for the ingest job first.** The ingest step stops waiting after 5 minutes so the SDM, vizzes and dashboard get built while rows load, and live ingests have run over 15 minutes. Post-build validation then counted rows on a half-loaded DLO and marked a good build "0 rows, failed". `wait_for_ingest(config, cp, q)` polls `cp["ingest_job_id"]` until `JobComplete`/`Failed` (up to `INGEST_WAIT_SECONDS`, 20 min) and saves `cp["ingest_state"]`; the build calls it once before Concierge capture, and validation re-checks with `ingest_budget=0`. A job still running after that is reported as still loading, not failed. A late `Failed` sets `ingest_done = False`, so running the build again re-sends the rows. Rows can lag `JobComplete` in queries, so the row count retries for up to 2 minutes. The job ID is saved as `cp["ingest_job_pending"]` the moment the job is created: Data Cloud allows one open job per object, so a build stopped mid-load and run again got 409 Conflict. `_clear_previous_ingest()` waits for that job (or aborts it if still `Open`), and `_create_ingest_job()` handles a 409 by waiting for the object's open job once; an `Open` job AIO didn't create is never aborted. Status checks go through `_ingest_job_state()`, which returns None on an error response or dropped connection (a failed check, not a failed job)
- Web UI builds: **the build log path belongs to the build, not the module.** `_build_log_file` was one global set by each new build, so with two builds running, both wrote to the log of whichever started last (live: a Tableau Next build's log stopped after 2 lines and the rest landed in a Pulse build's log). `start_build_log(q, path, header)` attaches the path to the build's progress channel (`q.log_file`) and thread; `progress(q, ...)` writes there. Never add module-level state for a build: builds run at the same time
- Web UI delete: **remote cleanup follows the checkpoint, not the active connection.** `_delete_remote_assets` reads `_next_profile_key` / `_pulse_profile_key` (falling back to `_profile_key`) and refuses if that connection is gone. It deletes dashboards, vizzes, SDMs, workspaces, then the data streams in `all_stream_names` with `?shouldDeleteDataLakeObject=true` (streams the build created, never ones it only found), then scoped CRM Accounts. For Pulse it deletes the definitions, the project, and the subscription group by `pulse_group_id` (never by name). Append to `all_stream_names` wherever a build creates a stream
- Web UI: **restart through `restart_helper.py`, never `os.execv` in place.** Re-exec'ing the server from its own Timer thread sometimes left nothing running and nothing in the log (seen twice on 2026-11-12, not reproducible on a fresh server). `_schedule_restart()` starts the detached helper and exits; the helper waits for the old PID and the port, then starts the server with output on `aio_launcher.log`. Start background jobs with `_start_job(label, fn)` so Restart and Update can see them (`_running_jobs()`); a restart stops every running job
- Connections: **`get_sf_token(config)` must resolve the config's own connection, never the active one.** Until 2026-11-16 a config passed without `profile_key` fell back to the active connection for the token cache: Test on one card showed another org, builds for a non-active connection could run in the active org, and a refresh saved one connection's tokens over the active one's (the likely cause of the Brad's-org entry below). `_sf_key_for()` matches the config's `refresh_token` + `client_id` and saves nothing when no connection matches. Pass `profile_key=` when you have it. `web-ui/mcp_client.py` had the same bug for the MCP token (fixed 2026-11-16): it matches the owner by `mcp_client_id` + the MCP token just used, because the REST token can rotate during a build. Any new code that saves a token must find its owner the same way
- Web UI jobs: **never let a background job open a browser login.** An expired refresh token makes `get_sf_token` start the OAuth flow, which in a Web UI subprocess can't be completed and fails with `Address already in use` on the callback port. Run job subprocesses with `AIO_NO_BROWSER_REAUTH=1` (or call `get_sf_token(..., allow_browser=False)` in-process), catch `connections.ReauthRequired`, and send the user to a Reconnect button (`/api/oauth/start`).
- Connections: **a connection whose login URL is `login.salesforce.com` saves whichever org the browser is signed into.** Since 2026-11-16 `connections.pin_login_url()` swaps a generic login URL for the org's My Domain after every successful login and token refresh (REST, browser re-auth, OAuth and MCP buttons), so this only bites a connection before its first use on v2.17.12+. The "Tableau Next & Slack" connection ended up holding Brad's org (its app ID and login) after a re-login done while signed into his org, so its dashboards were his. App IDs (ECA consumer keys) are per org. Re-point a connection with `org_bootstrap.authorize_and_save(profile, <My Domain URL>, <that org's consumer key>, alias=<sf alias>)`: it saves the My Domain as the login URL and refuses a login that lands in a different org than the CLI alias.
- Org setup: **some SEs' Salesforce CLI output isn't clean JSON.** On Brad's machine a CLI plugin printed warnings (`AccessibilityVisionExpert: no reviewers loaded for maturity level >= GA`, `SLDSExpert`, `UtamExpert`) and something moved the CLI's stdout to stderr behind a `[stdout-intercepted]` tag, so a successful `sf org login web` looked like a failure and REST replies came back as text (`'str' object has no attribute 'get'`). `org_bootstrap._sf()` / `_sf_rest()` strip the tag, read stdout then stderr, and decode the first JSON value past any text (v2.30.1–2.30.3, 2026-12-02). Run CLI commands through those helpers (`org_bootstrap.cli_body(r)` for `--json`, `cli_text(r)` for plain output), never `json.loads(r.stdout)` directly: `dataapps/embed.py` did, so Brad's data app picture failed with "Couldn't get a sign-in link from the Salesforce CLI (no URL)" (fixed v2.34.11, with `revintel/apply.py`, `crma_refresh.py` and the Rev Intel org list)
- Org setup: **`sf org display` redacts the access token** on current CLI versions, even with `--verbose`. Use `sf api request rest` for calls that need the CLI session; AIO's own calls use the token from its OAuth login.
- CRM Analytics MCP (`crma-beta`): **read-only, per-org URL, same MCP app.** 10 tools (list/get datasets, dashboards, lenses, folders; `get_xmd`; `execute_query` for SAQL), nothing that writes. The URL names the org: `https://api.salesforce.com/platform/mcp/v1/d/{My Domain}/analytics/crma-beta` (`org_bootstrap.crma_mcp_url()`), unlike Tableau Next's. AIO's `AIO_MCP_Client` token (`mcp_api`) works as is; the Agentforce Registry step in the Salesforce doc is only for Agentforce agents. `McpServerAccess` `DeveloperName` is `analytics_crma_beta`; it's in `OPTIONAL_MCP_SERVERS`, so an org without it reports `not_available`, not a failure. Query flow: `list_datasets` → `get_dataset` (gives `currentVersionId`, but not fields) → `get_xmd` (needs `versionId` `0Fc…` + `xmdType: "main"`) → `execute_query` with `load "<datasetId>/<versionId>"` (a bare name fails). Dataset apiNames get suffixes (`Opportunity1`), so look them up. `get_dashboard` returns the full state (~545 KB for Revenue Insights), so don't pull it into a chat context — large responses are a context-size problem, not a cost one. (Earlier note that every call uses Flex Credits was wrong — per internal Salesforce sources (2026-11-17), CRMA MCP usage isn't metered/charged; no need to route automated checks through REST `/wave/query` to avoid cost.) Verified on the Tab Next & Slack org 2026-11-11. Sandbox URL form not verified
- Data Cloud: **CRM data streams for custom objects are created with `POST /ssot/data-streams`** `{datastreamType: "SFDC", connectorInfo: {connectorType: "SalesforceDotCom", connectorDetails: {name: "SalesforceDotCom_Home", sourceObject: "Obj__c"}}, dataLakeObjectInfo: {category: "Other", dataspaceInfo: [{name: "default"}], dataLakeFieldInputRepresentations: [...], recordModifiedFieldName: "SystemModstamp"}}` (stream `Obj_c_Home`, DLO `Obj_c_Home__dll`; field names swap `__c` for `_c`). Types must match the CRM field: checkboxes are `Boolean`, but `IsDeleted` is `Text`. Start a sync with `POST /ssot/data-streams/{name}/actions/run` `{}`. **Fields can't be added afterwards over the API**: PATCH on the stream returns 200 and changes nothing, and PATCH on `/ssot/data-lake-objects/{dlo}` rejects `fields` ("setterless property"). Delete the stream with `?shouldDeleteDataLakeObject=true` (after deleting the SDMs on it) and recreate it, or add the fields in the UI. The connector's `sfdc_a360_sfcrm_data_extract` permission set has View All Data + View All Fields, so new objects need no grant (adding field permissions to it fails). In the SDM these fields read back as `Field_c__c`, so strip the suffix twice when matching (verified 2026-11-12, Tableau Next & Slack org)
- Data Cloud: **DMO mappings are created with `POST /ssot/data-model-object-mappings?dataspace=default`** `{sourceEntityDeveloperName: <dlo>, targetEntityDeveloperName: <dmo>, fieldMapping: [{sourceFieldDeveloperName, targetFieldDeveloperName}]}` (the key is `fieldMapping`, singular, even though GET returns `fieldMappings`; `fields`/`mappings` are rejected). The DLO's category must match the DMO's, or it fails with a misleading "Cannot map DLO type : Engagement , to DMO type : Engagement" (an `Other` DLO onto the Engagement DMO `ssot__AgentWork__dlm`). Category is fixed at stream creation, so recreate the stream (`category: "Engagement"` + `eventDateTimeFieldName`). A DMO can take several sources (the CRM stream and yours); Data Cloud adds the `KQ_` and DataSource mappings itself. `DELETE /ssot/data-model-object-mappings/{developerName}?dataspace=default` returns 204. GET with `?dmoDeveloperName=` lists every source mapped into a DMO, which tells you the CRM field behind each DMO field. On AIO Dev, ingest jobs into a freshly created Engagement stream returned 500 for 5+ minutes (2026-12-03), so for system-made objects (AgentWork, UserServicePresence, SurveyResponse, CaseHistory are not createable over the API) follow the Observability QBrix pattern instead: custom objects → SalesforceDotCom stream → mapping onto the standard DMO
- Data Cloud: **a CRM (SalesforceDotCom) stream's primary key can only be `Id`** ("only the field Id may be a primaryKey"), and a DMO mapping must include the DLO's primary key ("Unable to find Primary Key of DLO in POST request of Mapping Creation"). So rows synced from custom objects get their record Id as the DMO's `ssot__Id__c`, and any link between them (e.g. survey response → invitation) must hold record Ids: insert, read back by an external id, then update the link fields (`serviceinsights/seed.py` `_links`)
- SDO orgs: **the Case flows rewrite inserted cases.** On every new case, `SDO_Service_Case_Creation` / `SDO_Service_Case_Status_Updated` move High-priority cases to the Priority queue, clear `IsEscalated`, add a default entitlement + 3 SLA milestones and start live Omni routing (`PendingServiceRouting`) on open cases (probe, Tableau Next & Slack org, 2026-12-03). A bulk load of demo cases pauses them: `serviceinsights` saves each active Case-triggered flow's version (`FlowDefinitionView` → Tooling `FlowDefinition.ActiveVersion.VersionNumber`) in its checkpoint, PATCHes `Metadata.activeVersionNumber` to 0, and restores it in a `finally` (`seed … flows-restore` if a run is killed). Run the preflight (`seed … plan`) on a new org to see what fires
- Cases: **a queue must support Case to own one** ("INVALID_OPERATION: Queue not associated with this SObject type"). Omni-only queues (SDO's Messaging, General Voice) can be an Agent Work queue but not a Case owner; check `QueueSobject WHERE SobjectType = 'Case'`
- Metadata: **a PermissionSet's elements must be grouped by type in schema order** (`fieldPermissions`, then `label`, then `objectPermissions`); interleaving them fails the whole deploy with "Element objectPermissions is duplicated at this location"
- sf CLI: **`sf data upsert|import bulk` doesn't say which rows failed** ("failed to process 4 records"). Read `GET /jobs/ingest/{jobId}/failedResults/` (the job id is in the error's JSON `data.jobId` or its text). `serviceinsights/seed.py` `bulk()` prints them
- Sites: **a public Apex REST endpoint is a Visualforce `CustomSite` + the guest profile's class access.** Deploy the site (`siteType: Visualforce`, an index page, the standard `Unauthorized`/`FileNotFound`/`Exception`/`InMaintenance`/`BandwidthExceeded` pages), then deploy `{Site label} Profile` with only `<classAccesses>`. The URL is `https://{my-domain}.my.salesforce-sites.com/{urlPathPrefix}/services/apexrest/...`. A `without sharing` class needs no object permissions on the guest profile. Before class access it returns 403 (verified 2026-11-12, AIO Roadmap site)
- Data apps (Next): **the MCP's query check and preview only run in Claude Desktop / claude.ai.** `check_data_app_queries` / `get_data_app_check` stay `pending` forever from Claude Code or AIO (the preview is a UI those hosts render). `dataapps/next.py` runs every app query through `POST /semantic-engine/gateway` instead (`to_gateway()` maps the app query to the wire format; aggregations `SEMANTIC_AGGREGATION_METHOD_SUM/AVG/MIN/MAX/COUNT`, governed calcs `USER_AGG`; filter operators `In`/`NotIn`/`Equals`/`GreaterThan`/`LessThan`/`IsNull`/`Contains`, the others are checked without that filter). `publish_data_app` still builds and checks the page on the server. `edit_data_app`'s `newPreview` argument is in the schema but rejected ("Unrecognized field newPreview"): leave it out. The Data Apps (Beta) toggle (Setup → Tableau Next Features) has no API; without it the MCP lists no data app tools. A published app is an `AnalyticsDashboard` (`GET/DELETE /tableau/dashboards/{name}` find it). In calculations a model-level calc dimension is referenced bare (`[Display_Date]`). Verified 2026-11-23 on AIO Dev
- Data apps (Cloud): **the site needs Settings → Packages → Allow Packages**, or the view renders "Packages are not enabled on this site". `GET /api/exp/sites/{id}/packages/allowed-origins` returns 403 `403157` when it's off (`cloud.packages_allowed`). The VizQL Data Service REST API (`/api/v1/vizql-data-service/read-metadata` and `query-datasource`, PAT session) takes the same query JSON the app's `queryAsync` sends, calculated fields and relative `DATE` filters included, so AIO checks every app query before publishing. `TSC.ImageRequestOptions(viz_width=1400, viz_height=2200)` renders the whole page for the verify image. The "MCP Enabled" tag the internal playbook mentions isn't needed on SE sites
- Data apps (Next): **drafts expire some time after publishing.** `read_data_app_file` / `edit_data_app` on an old appId return "No data app draft …" (404). A new `create_data_app` with the same name is accepted, and publishing it to the same workspace replaces the deployed app in place (one `AnalyticsDashboard`, verified 2026-11-24). `write_draft` does this on its own. AIO ships no components or templates in the draft (the Coeur Mining `SiteMap` used to ship in every app and turned up on a university retention app, 2026-12-03): every visual, a map included, is designed by Claude for that app, in the page, with theme variables only (`color-mix(var(--sem-danger) …)`, no hex)
- Data apps ("Describe it"): **new measures or dimensions on a generated dataset mean a new schema.** `scenario.load_next` compares `schema_signature` with the demo checkpoint: on a change it removes the data app (`DELETE /tableau/dashboards/{name}`, 204), resets the builder's data phases, and `next_build` rebuilds the stream, model and workspace (its cleanup deletes the old ones). The app is then republished under the same name, so its URL doesn't change. The Cloud datasource is just overwritten (same LUID)
- Data apps (Next components): **read a React event before any state updater.** `setTip(t => …at(e)…)` read `e.currentTarget` after the handler returned, when React has set it to null: hovering the Coeur map showed "Couldn't display this: Cannot read properties of null (reading 'ownerSVGElement')". Compute positions in the handler (`const pos = at(e); setTip(t => …pos…)`). The server build check can't catch it; only hovering in the org shows it
- Embedding (live content in the Web UI): **Tableau Next dashboards embed; data apps don't, on either platform (2026-11-25).** Next: the Analytics Embedding SDK (`@salesforce/analytics-embedding-sdk` 2.1.0, from jsDelivr) signs in with a frontdoor URL. AIO's OAuth token can't mint one (`/services/oauth2/singleaccess` → 403 Invalid_Scope, no `web` scope), but the CLI can: `sf org open --url-only --path /lightning`. The org must list the page's origin under Session Settings → Trusted Domains for Inline Frames, type Lightning Out (`IframeWhiteListUrlSettings`; a deploy replaces the list, so merge with the existing entries). The SDK's `AnalyticsDashboard` then renders a regular dashboard, but a data app fails ("dashboard Component failed to load"). Cloud: a connected app (direct trust, created over REST, needs a site admin) with `domainSafelist` = exact `http://localhost:PORT` entries works. A bare `localhost` gives error 10092, and scheme-less entries are https-only in frame-ancestors. Load the Embedding API from the site (`{server}/javascripts/api/tableau.embedding.3.latest.min.js`; the tableauusercontent.com URL returns 403). The view loads, but the data app inside it can't fetch its package (`/api/exp/.../packages` → 401) whatever the token scopes. The plumbing is in `dataapps/embed.py`
- Data apps (Next): **a deployed app runs live in AIO without embedding** (verified 2026-11-26 on AIO Dev, Coeur + VV). The build is static: `vendor.iife.js` (the UI kit), `runtime.js`, `app.js` + 2 CSS, listed in the `data-app-assets` JSON on `/sfpage/c__{App}`. The org runs it in a sandboxed `about:srcdoc` frame whose `fetch` is a message channel. The parent posts `{t:"broker-port"}` with a `MessagePort`, the app sends `{t:"data", id, method, url, body}`, and the host replies `{t:"data:res", id, status, bodyText}`. Allowed requests (host.js): GET `query`, POST `ssot/query-sql`, GET `ssot/queryv2/*`, POST `semantic-engine/gateway`, GET `ssot/semantic/models/*`, POST `graphql` (UI API reads only). `query-sql` works with AIO's own OAuth token. `dataapps/snapshot.py` keeps the build when it takes the picture; `dataapps/live.py` + `/data-apps/next/live/<slug>` host it and proxy each request with the same allowlist. **Inline the CSS/JS into the srcdoc**: loading them from localhost fails with `ERR_BLOCKED_BY_ORB` (the frame's origin is opaque). In Playwright's sync API, don't read a response body inside the `response` handler: it stalls the page, so collect the responses and read them afterwards
- Claude calls: **a rate limit is waited out, not fatal.** `revintel/llm.call` (data apps, Rev Intel drafting, Describe it) used to stop a build on the first 429 ("Claude rate limit — wait a minute and try again", seen by an SE on the data app author step). Now a 429 or an overloaded response (503/529) waits for the server's `retry-after`, or 15/30/60/120 s, up to 5 times, logging each wait. A `retry-after` over 2 minutes is a usage cap, not a per-minute limit, so it stops at once with the API's own reason. The SDK runs with `max_retries=0` so every wait shows in the log. Don't add another retry layer around `llm.call`. **A direct Anthropic API key can be refused forever:** the API counts `max_tokens` against the key's output-tokens-per-minute limit up front, so a low-tier key with a limit under the 48,000/64,000 AIO asks for gets 429 `rate_limit_error` "Error" on every retry (Brad, 2026-12-02, data app Describe it). `llm.call` now reads `anthropic-ratelimit-output-tokens-limit` and stops at once with a message pointing to the Salesforce gateway; the Setup box notes when AIO is on a direct key. Test passes on such keys (5 tokens). **A Claude subscription token (`sk-ant-oat…`) saved as the key** got 429 "Error" with no rate-limit headers on Opus and Sonnet even for 5 tokens, while Haiku answered, so Test (Haiku only) passed. Builds now stop at once on it, Test tries every task model, and Setup won't save one (`claude_credentials.is_subscription_token`)
- Data apps (Cloud): **a VDS calculation's `fieldCaption` must be a new name.** Reusing an existing field's caption ("Queue Wait (Min)") returns 400 "Field Caption for a Calculation references existing field". In `cloud_reference.md`; the query check catches it
- Data apps (Cloud runtime): **in AIO's `aio.js`, never compare values with `parseFloat`.** `parseFloat("2026-11-01T00:00:00")` is 2026, so every month tied and sparklines drew unsorted (and the FCR spark read green while falling). `sortBy` compares numbers only when both values are numeric. Size SVG charts from the container (`body.clientWidth`), or a fixed viewBox scales its text with the card (huge labels on a full-width card). After changing `aio.js`, `python3 -m dataapps cloud repackage --slug S` republishes an existing app with it, no new Claude call
- Web UI pages: **don't name page functions after globals in `static/js/app.js`** (loaded after the page's script, so its `showResult` silently replaced the Data Apps page's own and the result card never appeared). The Data Apps page prefixes its functions `da*`
- Org setup: **MCP server activation is a Tooling API record.** Setup → API Catalog → MCP Servers → Activate sets `McpServerAccess.Active` (`DeveloperName` `analytics_tableau_next_pilot` = "Tableau Next Beta", `analytics_tableau_next` = "Tableau Next"). A fresh org may have no records at all; creating one with `Active: true` activates the server (verified 2026-11-06). `org_bootstrap.ensure_mcp_servers()` patches or creates it through the CLI session. The `TableauPilotMCPServerEnabled` org permission can't be granted from the org. `sf api request rest --include` prints the headers and body with no blank line between them.
- Revenue Intelligence talk track: **what each screen counts decides what the data must hold.** Sales Rep Command Center → Overdue Activities counts open tasks *on the opportunity* overdue for more than 12 days. The Account Management Inspector counts overdue activities **by contact** (a task with no contact is dropped: the featured deal's task carries one of the account's contacts) and escalated cases by the **`IsEscalated` checkbox**, not Status. Revenue Insights → Opportunities Needing My Attention: **No Activity** lists open deals with nothing logged on the opportunity itself (so the overdue task keeps the featured deal off it, by design), **No Next Step** lists deals with a blank Next Step (the featured deal), **Stuck in Stage** needs stage history the demo doesn't have; all fill for the *current month* only. The Commit Calculator's Step 2 "All" also lists other demos' early-stage deals with no Amount (shown as "–"): use Select Deal Category = Best Case. `revintel touches` sets all of it up and re-applies it after a roll (verified 2026-12-02, Tab Next & Slack org).
- Revenue Intelligence screenshots: **the Inspector follows the selected row, not the filter** (select the account's row by clicking a cell beside its name; the name opens a menu), **EAM's Cluster Analysis list is a canvas** (its labels aren't in the DOM: `screenshots._click_bar` finds the bars by colour and picks Red River's by its alphabetical rank among the table's accounts), and each account sits in exactly one tile, so pick **Where to Sell** before opening Whitespace. **A record page is assigned per app and profile**: Login-As the rep lands in the Q Branch app, whose Opportunity page has no Opportunity 360, so a shot can name an `app` to open first (`standard__LightningSales`). The shot options are `clicks` (a sequence), `select_account`, `select_bar`, `select_row`, `scroll_to`, `click`, `filters`, `app`.
- CRM Analytics **the EAM Inspector's `Days Since Last Activity` shows "–"**: the packaged `Account_Inspector` WaveComponent's `Activity_Details_1` step leaves its third `columns` entry unnamed, so Analytics names that column `C` while `number_14` and the Last Activity card ask for `DaysSinceLastActivity` (seen in the panel's live /wave/query response; the dataset value is fine). The component is a Metadata API `WaveComponent` (not on `/wave/components` or `/wave/dashboards`): `sf org list metadata -m WaveComponent`, retrieve, patch, deploy. The package ships three copies (`Account_Inspector`, `Account_Inspector_Leads`, which the EAM dashboard's Inspector page uses, `Account_Inspector_with_Predictions`), so patch every copy that has the step; keep the retrieved `package.xml` API version when deploying (a rewritten 62.0 rejected `useExternalFilters`). `revintel inspector-fix` does it.
- Data Cloud: **a blank CRM text field is stored as `''`, not null.** All 755 blank Next Steps on open deals in the Tab Next & Slack org's `ssot__Opportunity__dlm` were empty strings, so Concierge's "no next step" (an IS NULL filter) found none. Model a Yes/No flag instead (`revintel/agent_model.py` `Has_Next_Step`). The CRM `Opportunity_Home__dll` stream also carries no custom fields, and none can be added over the API (see the CRM stream entry), so Concierge questions on custom fields need their own table (verified 2026-12-03)
- CRM Analytics Metadata Bridge: **it rebuilds a model from the recipes' source objects; it doesn't copy datasets.** It's a Setup flow (no API) that picks dashboards, traces their recipes and dataflows to CRM objects, creates streams/DLOs/DMO mappings and generates a Tableau Next model (recipe formulas become calcs, XMD labels become names). It leaves out aggregate, multi-value and window formulas, dashboard SAQL, composite keys and metrics, and drops security predicates, which is most of what EAM / Revenue Insights compute. To get a dataset's rows into Data Cloud, read it with SAQL and load it through the Ingest API (`revintel agent-model`), or use a recipe with a Data 360 output node (input + filter + output nodes only; `enableWriteToDataCloud` in Analytics settings)
- Agentforce analytics agents: **an agent built in Agentforce Studio answers error 11002 "the data model X is not currently indexed for this tenant" until the org has Data Cloud Setup → Feature Manager → *Data Q&A Indexing and Semantic Enrichments* enabled** (UI only, no API found). The index is what Tableau Agent, Data 360 and the new analytics agents use to find a model. The older *Analytics and Visualization* agent and Concierge (MCP `analyze_data`, which AIO's checks use) answer on the same model without it, so AIO's checks pass while the new agent fails. The model's `agentEnabled` (PATCH `/ssot/semantic/models/{api}` `{"agentEnabled": true}`) was off on every model in the org; `revintel agent-model` sets it. A new agent also appears in the Agentforce panel only for users with access to it (a permission set's Agent Access, e.g. `Access Analytics Agent`; one `SetupEntityAccess` record, ParentId = permission set, SetupEntityId = the `BotDefinition` Id). Verified 2026-12-03, Tab Next & Slack org
- Tooling API: **a GET of a CustomField returns nulls that its PATCH rejects** (`Cannot deserialize instance of complexvalue from VALUE_NULL`). Strip every null from `Metadata` before sending it back; new picklist values are `{valueName, label, default}`. A new custom field has no field-level security for anyone until a permission set grants it (`revintel/ed_fields.py`, verified 2026-12-03).
