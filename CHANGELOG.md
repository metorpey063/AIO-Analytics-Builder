# Changelog

All notable changes to AIO Analytics Builder are documented here.

---

## 2026-12-18 — Data app chat adds fields to a Describe-it demo's data (v2.53.0)

### Added
- **On a demo whose data AIO generated ("Describe it"), the data app chat can add fields to the data.** An SE asked SNHU's app for term-to-term retention and preferred support model; the chat answered that it can't add columns to the semantic model and wrote a "for the data team" plan into the app. But AIO made that data. The chat now has a `data` intent, offered only when the demo has a Describe-it data model: it runs `python3 -m dataapps <platform> describe --slug S --change "…" --feedback "…"`, where Claude revises the saved data model (`scenario.redesign`: only what the request needs; every other field, its values and the signal stay), AIO regenerates and signal-checks the data, reloads it (new fields rebuild the stream and semantic model, as before) and revises the existing app onto the new fields. The chat bubble shows the design / data / load steps before the app's, and a failed data change says the saved change carries on when sent again. Apps on the org's own model keep the old answer: new fields go into that model first
- `/data-app` skill and CLAUDE.md document `describe --change`

### Verified
- A dry run (`plan_only`, live Claude) on SNHU's saved model: both fields added (Next-Term Re-Enrollment Rate, Preferred Support Model), every existing field unchanged, the signal check PASS. Not yet run end to end in an org

---

## 2026-12-17 — Log on data app chat changes; scrolling sidebar (v2.52.4)

### Fixed
- **A data app change made from the chat had no "Show the log".** Its progress bubble showed the steps only, while a change runs the whole build (Claude, checks, publish, deploy) for minutes. The bubble now has the same "Show the log" as the Build panel, filled from the start of the job, including when the page is reopened mid-change
- **On a short screen the left sidebar cut off its footer, so Ask Claude couldn't be reached.** The sidebar was a fixed full-height column with no scrolling. The links now scroll inside it and the footer (Ask Claude, connection status) stays in view; the whole sidebar scrolls as a fallback. Checked in Chromium at 560 and 420 px tall

---

## 2026-12-17 — Ask Claude reads data app checkpoints whole (v2.52.3)

### Fixed
- **Ask Claude misdiagnosed a data app crash from a cut-off file.** `read_demo_file` clips at 24K characters, and a Next data app checkpoint holds the page as one escaped JSON string followed by every earlier version (SNHU's was 153 KB). The assistant saw part of the page plus older QueryBoundary versions, decided revision 11 still used QueryBoundary, blamed the custom visual (whose rows were already guarded) and suggested a chat fix aimed at the wrong component. The real cause was a `DataTable` with no `measures` (v2.52.2). `*_data_app_*.json` files now read as the app's facts, its queries (id: aliases), the current page whole and a count of earlier versions (`assistant._data_app_view`)

---

## 2026-12-17 — Tableau Next data app tables on the GA kit; diagnostics hold the app's page (v2.52.2)

### Fixed
- **A Tableau Next data app with a table published and then showed only "This app failed to render. Cannot read properties of undefined (reading 'map')".** The GA kit's `DataTable` needs `entity` (the row dimension's alias) and `measures` (the column aliases) and calls `.map` on `measures` with no default. AIO's reference listed the import but not the props, so Claude wrote `<DataTable queryId="…" />` (SNHU, 2026-12-17). The reference now gives the props, and `check_app` (`_required_prop_problems`, `REQUIRED_PROPS`) refuses a DataTable without them, or one naming a column its query doesn't return, before publishing
- **Diagnostics now hold a data app's page whole** (`demo/<slug>_data_app_next_page.tsx`, secrets masked). The checkpoint copy cuts strings at 5,000 characters, which dropped the part of SNHU's page that reads the data, the likeliest place for a render crash. The org check also looked for the Next app under AIO's name instead of the server's (`deployed_name`), so a deployed app read as "missing in the org"

---

## 2026-12-17 — Tableau Next data apps on the GA UI kit; Describe-it diagnostics (v2.52.1)

### Fixed
- **Tableau Next data apps with a custom visual failed every publish on orgs with the GA data app kit.** The GA kit (seen from 2026-12-11) has no `connected/QueryBoundary` and rejects `useQuery` outside its new `connected/Query` component (rule `source-safety/no-data-hook`). AIO's reference still taught QueryBoundary + useQuery, so Claude went back and forth between the two server errors until the fixes ran out (SNHU, 2026-12-17: revisions 2–10, nothing deployed). This also hit an org that built the Mizzou app with QueryBoundary on 2026-12-05, before it was upgraded. The reference now teaches whichever kit the org has (`next.KITS`): `<Query id="…">{(q) => …}</Query>` by default, and useQuery + QueryBoundary for orgs not yet upgraded. A publish that says the kit's module isn't there switches kits once (`kit_from_findings`, saved as `cp["kit"]`) without using up a fix attempt. `check_app` flags useQuery/QueryBoundary on the GA kit before publishing, checks `<Query id>` against the spec, and requires a function child on both
- **My Demos → Diagnostics reported "LARGE DATA SET: about 1,365,000 rows" for a Describe-it demo that had 58,487.** It sized every demo as dimension combinations × 2 × months, which is how `/build-demo` data is shaped, not Describe-it's event-level data. Describe-it demos (`data_app_scenario` in the checkpoint) are now sized by `rows_sent`, and they no longer get the "No Concierge answers" finding (they load data only)

### Not verified yet
- A publish on a GA-kit org with a custom visual written for `<Query>`. The kit's `Query` signature was read from the org's own `vendor.iife.js` (`Query({id, children, skeleton})`, calls `children(state)`)

---

## 2026-12-14 — Tableau Cloud data apps take a file upload; model-choice guideline (v2.52.0)

### Added
- **`app.upload` in the Tableau Cloud data app runtime (`aio.js`).** The viewer drops a `.csv` or `.xlsx` on the page (or picks one), and the page joins its rows to a checked query's rows on the dimensions named in `match`, case and spacing ignored. It shows the file's columns beside the data's (tinted), optional `compare` gap columns ranked worst first (a percent gap in points), and which file rows didn't match. The filter bar narrows the file too, and the file survives a filter change. It's read in the browser only: nothing is saved or sent, and a reload clears it. Data that has to persist goes in through a Prep flow. `.xlsx` is read without a library (the zip inflated by the browser's `DecompressionStream`; shared and inline strings, dates from the cell's number format, the 1904 date system); `.xls` is refused with a "save as .xlsx or .csv" message. Limits: 10 MB, 50,000 rows. Asked for by a customer who blends manual Excel files with warehouse data today
- `cloud_reference.md` documents it for Claude (use it only when the SE asks for an upload; headline it as an action, since its numbers come from the viewer's file), and `check_app` checks the query id an upload names
- `tests/test_dataapps.py` `CloudUpload` (through `tests/js/upload_read.js` in Node): CSV quoting, currency, percent and leading-zero values, an openpyxl-written `.xlsx` with dates, percents and XML entities, refused file types, the join, duplicates, unmatched rows, ranking and filters
- `ENGINEERING_GUIDELINES.md` §17, **Use the right model for the job**: Sonnet for routine and documented work; when a Sonnet session gets Opus-shaped work (a new design, a change to a shared module like `aio.js`, debugging past two fixes, real trade-offs), it says so, writes a handoff summary and asks the user to switch with `/model`

### Fixed
- **The Web UI's Transfer Assets page failed on every Plan, Run and Remove** (Tableau Next and CRM Analytics) with `NameError: name 'kind' is not defined`: v2.50.0 put the `kind = …` line in `agent_analytics_run` instead of `transfer_run`, which reads it. Moved to `transfer_run`

### Not verified yet
- The file picker and drag-and-drop inside Tableau Cloud's extension frame. Tested in Chromium against a stand-in for the Extensions API, not yet on a published app

---

## 2026-12-11 — Tableau Next data apps use the server's deployed name; big builds wait longer (v2.51.1)

### Fixed
- **A Tableau Next data app opened blank.** The server now gives each data app its own name (a hash on the end, cut to fit: `AIO_legal_ma` became `AIO_legal_m_41e7dace9c6f751e036d2982`) and builds the starter page and `src/app.tsx`'s import under it. AIO wrote Claude's page to `src/pages/AIO_legal_ma.tsx`, which nothing imported, so the published app showed the empty starter. `write_draft` now reads `dataApp.name` (on create, and from an existing draft), saves it as `deployed_name`, and writes the page and spec under it. The workspace check, `created`, remove, the "Describe it" rebuild and the embed route use `dashboard_name(cp)`. Before, remove found nothing at the old name, reported "already gone" and left the app behind, and the build log said "app not listed in the workspace yet" on every build. Repair an existing app with `python3 -m dataapps next repackage --slug S`
- Data app reference: a Sum measure's KPI tile covers one bounded period, not all time (a tile read 2.8M under a "140K a month" headline), and legends show a `calculation`'s raw alias, so charts with a legend should use governed calcs

### Changed
- Large builds wait longer: the Pulse indexing wait grows past 50k rows (`pulse_index_wait`: 30 s + 30 s per extra 50k) and the ingest wait grows past 100k rows (`ingest_wait_budget`: 20 min + 1 min per extra 10k). Neither is proven at 250k rows yet
- `tests/test_large_builds.py` covers both waits and the deployed-name write

---

## 2026-12-11 — Presenter-ready walkthroughs (v2.51.0)

### Added
- **Story-arc note and runtime** under the Pulse Click Path and Concierge Prompts intros (what's wrong → where it's worst → why → who is at risk → what to do, about N minutes, slow down on "where" and the at-risk example)
- **Before you start / If it doesn't show** on every Click Path and Concierge step (Pulse indexing lag, the Year to Date filter, Concierge 404 → Retry Concierge, a counter-trend that also declines)
- **Presenter Tips** section after the click path (no page reloads, set app context first, show the number that matches the story, keep talking through AI waits, name the feature)
- **Speakable check** (`walkthrough_tips.speakable_problems`): `close_loop.py plan` prints what a presenter or voice would stumble on in each `Say:` line
- Ideas adapted from the demo-video-producer skill's script format. `walkthrough_tips.py`, `tests/test_walkthrough_tips.py`

---

## 2026-12-11 — Transfer Assets copies CRM Analytics dashboards (v2.50.0)

### Added
- **CRM Analytics in Transfer Assets** (`python3 transfer_assets.py <list|plan|run|verify|remove> --kind crma`, Web UI **Asset type** toggle, skill section): copies dashboards with the datasets they read into one new app in the target org. `crma_transfer.py`:
  - **Plan (read-only):** per dataset create / update / copy as `<name>_copy`, per dashboard create / update in place / blocked, plus warnings. A dataset or dashboard in the target that the transfer didn't create is never written over
  - **Run:** rows are paged out of the source with SAQL, uploaded with `crma_uploader`, then the user XMD (labels, formats, member colours) is copied; each dashboard's state is rewritten to the target's datasets and posted with its own developer name (links between transferred dashboards are patched to the new ids), and is never posted while a source id is left in it
  - **Verify:** row count and every measure total per dataset against the source, and every `saql` step of each dashboard runs in the target
  - **Remove:** deletes only what the checkpoint says the transfer created, in order (dashboards, datasets, app)
  - Refused: managed apps (Revenue Insights, EAM…), trended datasets, datasets over `--max-rows` (2,000,000). Warned: recipe-written datasets (static snapshot), security predicates (copied only with `--keep-predicates`), LWC widgets the target lacks, images, links outside the transfer, multi-value fields
  - Verified Tableau Next & Slack → AIO Dev2 with the Virgin Voyages dashboard (49,152 rows, exact counts and totals), a second run (nothing re-uploaded, dashboard updated in place), remove, and the whole flow from the page
- `crma_dashboard_builder.create_dashboard` / `upsert_dashboard` take `name` and `api_version` (a re-posted export needs v66.0)
- `tests/test_crma_transfer.py` (18 tests)

### Fixed
- The Transfer Assets page's result box never appeared: its `showResult` was replaced by the one in `static/js/app.js`. Renamed to `xfShowResult`

### Not done
- Lenses (out of scope: dashboards only), recipes and dataflows, multi-value fields
- CLAUDE.md Known Pitfalls: dashboard re-POST rules, SAQL paging and the 308 retry, user XMD PUT keys, `showResult` name clash
## 2026-12-11 — The assistant diagnoses from facts and proposes repairs you confirm (v2.49.2)

### Added
- **Diagnostics for the assistant** (`web-ui/diagnose.py`): `diagnose_build` reads the demo's checkpoint and log and returns grain, expected rows, phases done and not done, the ingest job's last state, Pulse and Concierge captures, data apps, the log's warnings and failed checks, and rule-based FINDINGS (a very large table, data still loading when later steps read it, a build that stopped). `check_demo_in_org` compares with the org read-only: the ingest job now, the table's rows against the rows the build sent (STALE ROWS), and whether the checkpoint's dashboards, vizzes, model and data app still exist. `check_environment` covers version, packages, the picture browser and the Salesforce CLI. The assistant is told to start from these, not to infer a cause from log lines
- **Confirmed repairs** (`web-ui/assistant_actions.py`): the assistant proposes one fixed action (retry Concierge / Pulse insights / pictures, resume or clean rebuild, remove a demo's assets or one data app, mark phases not done with a checkpoint backup, update AIO, restart) and the chat shows a card with what it will do and what it touches. It runs only on Confirm, once, through the same endpoint as the My Demos button. Refused while a job runs, for an unknown demo or action, and for any phase outside a whitelist. No shell, no code or config changes
- **Diagnostics bundle:** My Demos → **Diagnostics** (`/api/demos/<slug>/diagnostics?org=1`) downloads a zip with the diagnosis, the org check, the environment (version, git revision, packages), the connections list, recent jobs, the demo's checkpoints and log tails (500 lines) with secrets masked (secret-named keys, `sk-ant-`, Bearer, session ids, JWTs, refresh tokens) and long strings cut. `config.json` is never read. The assistant tells users to send it when the cause is a bug in AIO or unclear
- Tests: `tests/test_diagnose.py`, `tests/test_assistant_actions.py`

### Not done
- The card in the browser hasn't been clicked through with a live assistant (endpoints and logic are tested)
- Pulse isn't checked in the site by `check_demo_in_org` (a PAT sign-in ends other sessions)

---

## 2026-12-11 — Clean rebuild: remove a demo's existing assets first; delete covers data apps; big-data warnings (v2.49.1)

### Added
- **Existing Demo → Use: "Remove the existing assets first"** (on by default). `run_build` removes the demo's earlier data apps, dashboards, vizzes, SDMs, workspaces, data streams with their rows, Pulse definitions/project/group and scoped CRM Accounts, then resets the checkpoint to the story and Build page inputs only (`demo_cleanup.fresh_checkpoint`). Nothing built earlier is resumed or reused
- `web-ui/demo_cleanup.py`: the remote cleanup moved out of `app.py` (`delete_remote_assets`, `demo_connection`), plus `remove_data_apps` (runs `python3 -m dataapps next|cloud remove`, before the workspace goes) and `remove_everything`. Tests: `tests/test_demo_cleanup.py`
- Build log warnings: more than 100,000 generated rows (grain × dimension combinations × 2), and a table holding more rows than the build sent (leftovers from an earlier build)

### Fixed
- Deleting a demo left its Tableau Next and Tableau Cloud data apps behind
- A rebuild of an existing demo resumed the old checkpoint and loaded over the old stream: the load is an upsert on Record ID, so a rebuild at a coarser grain (daily 350,880 rows, then weekly ~50,000) kept ~300,000 stale rows mixed in. Metrics, Pulse indexing, Concierge (504) and the data app all ran on that table

---

## 2026-12-09 — Agent Analytics: Salesforce's Agentforce analytics with a customer's agent and story; Tableau Next features in org setup (v2.49.0)

### Added
- **Agent Analytics** (`/deploy-agent-analytics`, Web UI page **Agent Analytics**, replacing the Coming soon card): fills the Service Agent Analytics dashboard and Agentforce Studio → Observe (Analytics, Sessions & Intents) on any org with Data Cloud and Agentforce
  - **Draft:** Claude designs a small service agent named by the SE (4–6 subagents) and ~90 days of its conversations from the customer research, or from an AIO demo already built for that customer. AIO checks the draft by generating it: the subagent the story names as the problem must come out worst. Feedback revises it
  - **Build** (`run`, resumes): Salesforce's whole Agent Analytics setup (Session Tracing and Audit and Feedback clicked on in Setup, the permission sets for the SE and the Platform Integration User, the Service Agent Analytics app through the App Framework), publishes and activates the agent, waits for Session Tracing to provision, adds AIO's own observability objects, streams and DMO mappings next to Salesforce's, loads the story and reads the dashboard's own metrics back
  - The story carries what the dashboards count: Salesforce's `std_` deflection / escalation / abandonment scores, `CLOSED_TRANSFERRED` session ends, and the org Id on every row
  - Verified on a fresh Q Branch org: the tiles show the story's rates and Sessions & Intents lists the customer's sessions
- **Tableau Next features in AIO's org setup** (`org_bootstrap.py features`, the setup page's last step): turns on Tableau Next itself when it's off, then the 19 features the Tableau Next & Slack org uses, by clicking Setup's toggles and checking each after a reload. Data Apps (Beta) is left to the SE

### Changed
- `agentobs` loads into either the SDO QBrix objects or AIO's own copies (`object_prefix`); the CFA demo's data is unchanged
- `org_bootstrap._sf` retries a network blip ("fetch failed") like revintel's CLI helper
- CLAUDE.md Known Pitfalls: Agent Analytics provisioning order and sole DMO mappings, what the dashboards filter on, per-object relinking, Q Branch example agents arriving unpublished, Setup toggles over metadata

## 2026-12-09 — Rev Intel demo-prep fixes: Concierge forecast check, "untouched" accounts, Account Lifecycle labels (v2.48.2)

### Fixed
- `revintel agent`: the forecast check asked "What are my team's commit and best case forecasts this quarter?", and "forecasts" made Concierge project the metric forward: it answered Commit and Best Case as -0.00 and still passed (the question checks no numbers). It now asks "How much of my team's open pipeline closing this quarter is in Commit and how much is in Best Case?", which reads the current totals (Osmose: $2,053,500 / $5,420,900, matching CRM)
- `revintel agent-model`: a new business preference sends "untouched", "not touched", "no activity" and "gone quiet" questions to the Account Lifecycle alert "Account untouched 90+ days". The new Agentforce analytics agent used the account health table's Days Since Last Activity instead, and Einstein Account Management doesn't leave that blank on an account with no activity at all (Palouse Country read 20 days with no task, event or `LastActivityDate`), so it answered "none of your 14 accounts" when one was flagged
- `revintel lifecycle --load`: the Account Lifecycle dashboard's section labels (The Lifecycle, Coming Up, Next Actions) were one grid row tall and cut off on the Account page; they're two rows now, and the widgets below move down to make room

### Known issues
- Generated tasks are all `TaskSubtype = Task` / `Type = Call`, even the "Email – …" ones, so the Einstein Account Management Inspector's per-contact Calls and Email counts read 0. `TaskSubtype` can only be set on create, so existing tasks have to be re-created; that gives them today's `CreatedDate`. To be fixed in `revintel/generate.py` and `roll.py`
- In the agent model a sent proposal's Days Out is negative, so "how many days has each proposal been out?" returns nothing; "Which of my proposals have been out more than 90 days?" (the alert) works

---

## 2026-12-08 — Windows: the Web UI runs in UTF-8 mode (v2.48.1)

### Fixed
- On the first real Windows install the one-liner finished, but the home page returned 500: `'charmap' codec can't decode byte 0x90` reading CHANGELOG.md. Windows Python reads and writes files as cp1252 unless told otherwise, and AIO's files are UTF-8 (about 330 file reads and writes name no encoding). On Windows the server now restarts itself in Python's UTF-8 mode (`-X utf8`, as a child process), and `PYTHONUTF8=1` reaches every build, job and restart it starts. `AIO Builder.bat` and `install.py` set it too. Tests in `tests/test_windows_launch.py`

---

## 2026-12-08 — Windows one-line install (v2.48.0)

### Added
- `install_windows.ps1`: Windows SEs paste one line into PowerShell (`irm https://raw.githubusercontent.com/metorpey063/AIO-Analytics-Builder/main/install_windows.ps1 | iex`). It installs Python 3.12, Git and the Salesforce CLI if they're missing (winget first; otherwise the python.org installer per user and portable MinGit, so no admin rights for Python or Git; the Salesforce CLI is optional and only warns if it can't install), clones AIO to `%USERPROFILE%\AIO-Analytics-Builder` (or updates it), adds an "AIO Builder" Desktop shortcut and runs `install.py --fresh`. Running it again updates AIO and keeps connections and demos. Not yet run on a Windows machine
- `install.py --fresh` installs where `install.py` is, without the "have you used AIO before?" prompt (tests in `tests/test_windows_launch.py`)
- QUICK_START.txt has Windows install, launch and troubleshooting steps: the one-liner first, a manual install (git clone, not Download ZIP, so the Update button works) as the fallback

---

## 2026-12-07 — Pulse metrics show % and $ (v2.47.1)

### Fixed
- Pulse metrics were all created as plain numbers, so rates showed as 0.85 and money had no $, and the walkthrough told SEs to change the format by hand. The API does take formats: the percent type is `NUMBER_FORMAT_TYPE_PERCENT` (the `…_PERCENTAGE` name AIO had tried is what returns "Invalid request"), and `NUMBER_FORMAT_TYPE_CURRENCY` works too. The Pulse build now sets percent on 0-1 rates and currency (USD) on money right after creating each metric. Verified on Tableau Cloud: a stored 0.85 reads "84.52%". Tests in `tests/test_pulse_format.py`

---

## 2026-12-07 — Rebuild a demo exactly as it was built (v2.47.0)

### Added
- **Build Demo → Existing Demo → Use** now rebuilds the same demo: it loads the saved story (metrics, dimensions and values, culprit, drill-down, counter-trend, onset) and the Build page inputs (use case, audience, notes, outputs, connections, dashboard templates, brand colors, data app), with no new research or Claude call. The Story step shows it with **Regenerate story** for a new one. Before, Use filled in only the company and generated a new story, so a rebuild after a failed run or an AIO fix came out as a different demo. Builds now save their inputs (`_build_inputs`); older demos get what their checkpoint holds. Tests in `tests/test_exact_rebuild.py`

---

## 2026-12-07 — Pulse builds on big sites get their Tableau dashboard (v2.46.2)

### Fixed
- A Pulse build skipped its Tableau dashboard on sites with more than 100 datasources: the workbook looked up its datasource in the first page of the site's list only (TransPerfect, on a site with 376). It now looks it up by ID, or by name across every page. The same first-page lists made the Connections page's datasource, project and workbook counts stop at 100, and the Pulse validator could create a second "Pulse Validator" project
- A second **Build Demo** click while that demo was already building (e.g. after ticking Data App) quietly showed the running build and dropped the new settings. The page now says the running build won't pick them up
- A rebuild overwrote the only log of the previous run; that log is now kept as `{slug}_build.prev.log`

---

## 2026-12-07 — Pulse workbook business preferences are attached automatically (v2.46.1)

### Changed
- The Pulse build now publishes its workbook with the Tableau Agent business preferences already inside, so the SE has nothing to upload. Tableau Cloud keeps a workbook's Dashboard Q&A preferences as `Resources/Agent/BusinessPreferences.md` in the `.twbx`; `twb_builder.publish_twb(..., business_preferences=...)` packages the workbook that way (verified: Tableau Agent lists all 16 preferences of a workbook AIO published). The walkthrough section says they're on and keeps the file for a re-upload after a republish from Tableau Desktop

---

## 2026-12-07 — Business preferences for the Pulse workbook (Tableau Agent) (v2.46.0)

### Added
- Pulse builds that publish the Tableau workbook also write its Tableau Agent business preferences (`{slug}_workbook_business_preferences.md`, the file Dashboard Q&A takes: one `#` line per preference, capped at 50 preferences / 8,000 characters, without the answer-style lines the workbook feature doesn't support). The walkthrough gets a **Business Preferences (Tableau Agent)** section with a download link and the upload steps: Tableau Cloud has no API for workbook business preferences (the Tableau Knowledge API only takes graph-wide ones). Older demos get the file and section the next time their walkthrough is rewritten

### Fixed
- Business preferences (Tableau Next SDM too) named the wrong counter-trend metric (the first "higher is better" metric, often the lead metric itself) instead of the story's `signal_plan` one, sorted a higher-is-better lead metric "descending — worst first" (worst first is ascending there), and doubled the company name when the overview started with it ("Virgin Voyages is virgin Voyages is…"). Tests in `tests/test_business_preferences.py`

---

## 2026-12-07 — Story generation survives a JSON slip (v2.45.5)

### Fixed
- The Build page's Story step failed with "AI returned malformed JSON: Expecting ',' delimiter: line 121 …" when Claude's story reply had one syntax slip (an unescaped quote or a missing comma). Story generation now sends the broken JSON back once with the error for a corrected copy, as the data app engine already does (`revintel.llm.ask_json`). Tests in `tests/test_story_json.py`

---

## 2026-12-07 — Windows: the installer and Restart work in folders with spaces (v2.45.4)

### Fixed
- On Windows, `py install.py` finished and then failed to start the Web UI when AIO's folder had a space in its path (`can't open file 'C:\\Users\\...\\Builder'`): `os.execvp` there passes arguments unquoted. The installer now runs the server as a child process, and its last message names `AIO Builder.bat` (it said `AIO Builder.command`)
- The Web UI's Restart and Update on Windows: the restart helper had the same `os.execv`, and its "is the old server still running" check used `os.kill(pid, 0)`, which on Windows terminates the process and then crashes once it's gone. It now asks Windows directly (`OpenProcess` + `GetExitCodeProcess`). Tests in `tests/test_windows_launch.py` (mocked; not yet run on a Windows machine)

---

## 2026-12-07 — Connections: the Tableau Next MCP card is gone (v2.45.3)

### Removed
- The Connections page's **Tableau Next MCP → MCP Server Config** card and its `/api/test-mcp` check. It only looked for the project's `.mcp.json`, which Claude Code in the terminal reads and the Web UI never uses, so it showed "Not configured" on machines where MCP worked (the Web UI's MCP login is per Salesforce connection: Authorize MCP)

---

## 2026-12-07 — Data apps: rate KPIs show as %, room around the logo (v2.45.2)

### Fixed
- Tableau Next data app KPI tiles showed 0-1 rates as 0.86 instead of 86%: the UI kit only formats percent when the query result marks it, and a Percentage calc can come back unmarked. The reference now has Claude pass `format` on rate tiles, and the app check flags a rate tile without one before publishing
- A branded Next app's logo sat tight against the top-left corner: the branding instructions now give the header padding

---

## 2026-12-07 — MCP logins reuse their access token (v2.45.1)

### Fixed
- AIO refreshed the MCP login every time it started an MCP client (a data app build: at the start and again at publish), and threw away the access token Authorize MCP returned. With Salesforce holding refreshes for minutes on some orgs today, the second refresh is where Brad's redesign failed. The access token is now kept on the connection (`_mcp_token_cache`, expiry read from the token), saved by Authorize MCP and by every refresh, and reused until it has under 2 minutes left; a 401 drops it and logs in once more. Tests in `tests/test_mcp_token_owner.py`

---

## 2026-12-07 — Data app as a build output, with customer branding (v2.45.0)

### Added
- **Data App** output on the Build page: after a Pulse or Next build, Claude designs a data app on the demo's own data and story and publishes it (Tableau Next on the demo's model, Tableau Cloud on its Pulse datasource, or both). Claude's design questions appear on the form before the build starts. A failed app warns and never fails the build; the settings sit outside `outputs`, so ticking it on a rerun doesn't rebuild the demo. `/build-demo` offers the same at the end
- **Use customer branding** (Build page, `/data-app`, `python3 -m dataapps <platform> build --brand <website>`): AIO reads the logo, colors and fonts from the company's website (`customer_qa.brand`), with the story research's colors as a fallback, and Claude builds the app with them. Cloud packages the logo; Next gets it as an AIO-written `src/brand.ts` the page imports. Kept for later revisions. Verified on Tableau Cloud with the Virgin Voyages demo (logo, brand red, font)
- ROADMAP: richer demo data (named entities, a volume and a money measure, every dimension designed), from the Virgin Voyages data app review

### Fixed
- A data app on a demo that was rebuilt (new semantic model or datasource) moves to the new data instead of stopping with "already has a data app"
- When Salesforce keeps an MCP login busy through every retry, the error says to try again later or click Authorize MCP (seen on AIO Dev and Brad's org today: refreshes held for minutes while the REST login answered at once)

### Verified
- Tableau Next too (AIO Dev, after v2.45.1 got its MCP login working): the logo from `src/brand.ts`, the brand red accent and the font all render in the org

---

## 2026-12-07 — MCP login never holds the config lock over a network call (v2.44.7)

### Fixed
- v2.44.4 held `config.json.lock` while the MCP token request ran. A token call that stalled (seen once, 12+ minutes) kept the lock the whole time, so every other AIO process that saves config (token refreshes, builds) waited on it. Refreshes now queue on a lock inside the process only, the token call has a 60-second read timeout, and a stalled call is retried like `concurrent_request`. Test in `tests/test_mcp_token_owner.py` (fails on the v2.44.4 code)

---

## 2026-12-07 — A failed data app publish keeps Claude's change (v2.44.6)

### Fixed
- When a Tableau Next data app change failed after Claude had written it (a publish or MCP error), the written change was thrown away and trying again meant another full Claude call (26 minutes for Brad's redesign). The change is now saved in the app's checkpoint (`pending`) until it's published. In the chat, "try again" or the same request sent again publishes it with no new Claude call, and the failure reply says so. The saved change is used only while the app is still the one it was written against (`dataapps.common.pending_change`). Tests in `tests/test_data_app_pending.py`

---

## 2026-12-07 — Rev Intel walkthrough: Account Lifecycle on the Account page; demo work orders survive the Sunday refresh (v2.44.5)

### Changed
- The Rev Intel walkthrough's step 5 (the whole account on its record page) is the **Account Lifecycle** dashboard when it's built (it replaced Account 360 on the Account page; Opportunity 360 stays on the Opportunity page), else Account 360 as before. Its lines are read from the featured account's lifecycle rows: the lit tiles and their next steps, the stage path, the most urgent actions and the line to say. The step's screenshot scrolls to the dashboard (`scroll_offset`, a new screenshot option, clears the record page's sticky header). "Before the demo" says to run `lifecycle --load` after the roll

### Fixed
- The SDO's Field Service Weekly Refresh (Sundays 6 AM ET) set 8 demo work orders to In Progress on 2026-12-06, so the featured account's project kick-off vanished from "Starting in 30 days". `lifecycle --apply` now puts each demo work order back to its planned status (one whose start date has passed stays In Progress)

---

## 2026-12-07 — MCP login survives a concurrent refresh (v2.44.4)

### Fixed
- A data app change could fail at the publish step with `MCP auth failed: 400 {"error":"concurrent_request"}` (Brad, after a 26-minute redesign; the app stayed unchanged). Salesforce refuses a refresh of the MCP login while another refresh of the same token is in flight. AIO's own MCP refreshes now queue on the config lock, and a `concurrent_request` is waited out (2/4/8/15 s) and retried with the token the connection holds by then. Tests in `tests/test_mcp_token_owner.py`

---

## 2026-12-07 — Agent Analytics: coming soon card and plan (v2.44.3)

### Added
- Homepage **Agent Analytics** card (In the Works, Coming soon): Agentforce Studio Analytics and Optimization filled with a synthetic agent story on any org with Data Cloud
- ROADMAP.md: the Agent Analytics plan (spike, capture, deploy, agent, story, load, Web UI page), with how the agent DMOs take their data today

---

## 2026-12-07 — Data app chat changes fit: the whole current app goes in, an unchanged spec stays out (v2.44.2)

### Fixed
- Brad's pop-up book redesign failed twice with "cut off (96,000 max tokens)". Three causes, three fixes:
  - A chat change sent Claude the current app cut at 60,000 characters, so a large page arrived with its end missing and Claude rebuilt the rest. The whole app is sent now (Next and Cloud)
  - A Next revision always wrote the query spec back whole, even for a restyle. Claude can now answer `"spec": "unchanged"` and the current spec is kept (and still checked)
  - The cut-off retry now asks for the models' full 128,000 tokens at medium effort: thinking shares the budget, and at high effort it left no room for the page

---

## 2026-12-05 — Account Lifecycle dashboard redesign; the 6:30 digest retries a failed run (v2.44.1)

### Changed
- **Account Lifecycle** (CRM Analytics, `revintel <demo> lifecycle --load`) redesigned from `CRMA_BUILD_PLAYBOOK.md` §5/§10: a navy header with a live "N items need action" and today's date; alert tiles that tint red / blue / amber / green with an icon and the next step ("Chase the signature") when the account has that alert, and turn white with a grey "All clear" when it doesn't, so on the record page the account's own problems stand out; the lifecycle as a path of stage cards (Deals › Proposals › Contracts › Projects with count, $ and status split) instead of a bar chart; a **Coming up** chart (deals closing, contracts ending, projects starting by month, next 6 months); and Next actions with a coloured-dot Signal and plain timing ("Waiting 64 days", "Starts in 2 days"). Fits the Account page at ~650 px tall
- The `AIO_Account_Lifecycle` dataset gains `Signal`, `Timing` and `Milestone`; the Milestone colours are set in the dataset's XMD after every upload, so a series keeps its colour on accounts that don't have every series. `--load` runs every dashboard query against the uploaded dataset before saving and stops on a failure

### Fixed
- The 6:30 digest sent nothing on 2026-12-05 (a Saturday, Salesforce's maintenance morning) and the org kept no error: the job fired, and nothing counted against the day's email limit; a run scheduled the same way an hour later sent fine. A run that fails now emails the error to the recipient's user record and retries 20 minutes later (twice at most); `digest` (dry run) shows the last run, pending retries and the day's email count, and `--remove` / `--apply` clear pending retries

### Added
- `lifecycle --apply` gives the featured account (`out/featured.json`) its full lifecycle, so the Account page the demo opens shows most alerts at once: the contract the open renewal replaces (ending near the renewal's close), an unsigned contract on another recent win with its project starting in 12 days, and an unanswered multi-year option on the renewal sent 100 days ago. Each piece is skipped when the account's deals don't support it, and `--reset` removes them with the rest
- `tests/test_revintel_lifecycle.py`: the timing wording, and that every layout entry, widget binding and chart step refers to something the dashboard has (CRMA saves broken references and shows the error only when opened)

---

## 2026-12-04 — Rev Intel past the opportunity: quotes, contracts, projects, a 6:30 AM digest, business units and the customer's own stages (v2.44.0)

### Added
- **`revintel <demo> lifecycle [--apply] [--reset]`**: Quotes on open late-stage deals (about a fifth sent 90+ days ago), Contracts on each account's latest won deal (Activated, or Awaiting Signature with some unsigned 60+ days) and Work Orders as projects on the signed ones, built from the deals in the org. `--load` uploads `AIO_Account_Lifecycle` and creates the **Account Lifecycle** CRM Analytics dashboard for the Account page: five alert tiles (projects starting in 30 days, contracts unsigned 60+ days, proposals out 90+ days, account untouched 90+ days, contracts expiring in 12 months), where the account's work sits, and the next actions
- **`revintel <demo> digest [--apply] [--send] [--preview] [--remove]`**: a scheduled Apex job (`AIO_Lifecycle_Digest`, with its test) that emails each rep's calls to action at 6:30 in the presenter's time zone: today, this week, the next two weeks, every line a link to the record, with the dashboard's rules. `DIGEST = {"reps", "recipient", "time", "to"}`; `to` sends to a real address instead of the user record's email
- **`revintel <demo> business-unit [--apply]`**: `Opportunity.Business_Unit__c` from each deal's largest product (`BUSINESS_UNITS` in the config)
- The Concierge model gets an **Account Lifecycle** table (when the demo has lifecycle records), so "what's coming up in the next 45 days?" has an answer, and Deals carry Business Unit. `agent` asks four more questions when they're there (coming up, stale proposals, quiet accounts, pipeline by business unit)
- `RENEWAL_STAGES` can name a `"proposal"` stage between mid and late (e.g. Proposal Sent); `config.renewal_stage()` is the one rule `generate` and `roll` use

### Fixed
- The walkthrough's fallback stage categories had Negotiations as Commit and Initial Renewal Discovery as Best Case (the org says Best Case and Pipeline); the org's own categories still win when it can read them

### Changed
- `ed_dataset.upload_csv()` is shared by the Einstein Discovery and lifecycle datasets
- `/update-rev-intel` step 13 and CLAUDE.md Known Pitfalls: contracts insert as Draft, CreatedDate rules, the SDO Work Order forms flow, stage value sets, demo-org email delivery

---

## 2026-12-04 — Claude calls over the Salesforce gateway are streamed (v2.43.1)

### Fixed
- A big data app change (Brad's pop-up book spread) failed after 38 minutes with `ReadTimeout … (read timeout=1800)`: the 48K reply was cut off and the 96K retry was still being written when the single waiting request gave up. `revintel/llm` now calls the gateway's `invoke-with-response-stream` and reads Bedrock's event stream itself (no AWS library), so a long reply only has to keep arriving, not finish within a fixed time. Thinking streams as summaries (`display: "summarized"`), because hidden thinking sends nothing until it ends; only the reply text is kept. A stream silent for 10 minutes counts as dropped. Throttling and overload mid-reply are waited out like before. Tests: `python3 -m unittest tests.test_llm_stream`

---

## 2026-12-04 — Full Refresh from AIO, and service volume you can measure per hour (v2.43.0)

### Added
- **`python3 -m agentobs demos/{slug} full-refresh`**: Full Refresh of every SDO Agentforce Observability stream through the Data Cloud UI (the only way deleted rows leave the DMOs). Run after `redate` the day before a demo
- `serviceinsights` config `online_hours` (e.g. `[3, 4]`): hours a day each rep is online on this queue, so work items per online hour come out realistic at demo volumes (short blocks get one break instead of lunch + break)

### Fixed
- **A reload after `seed reset` skipped relinking the CSAT surveys**, so Average CSAT came out empty: the survey-link step now runs on every `apply` (it only touches rows still holding keys) and `reset` clears it
- `agentobs verify`: the session date range query no longer fails on an ambiguous column

### Changed
- CLAUDE.md Known Pitfalls: Full Refresh through the UI (and a second request cancels the first), the v68 viz filter shape, managed Chrome blocking the Playwright MCP browser

---

## 2026-12-04 — Data apps: a cut-off Claude reply is asked again with more room (v2.42.3)

### Fixed
- A big data app change (Brad's "redesign it as a pop-up book") failed with "Claude's reply was cut off (max tokens)". The page and the spec come back whole in one reply, and the thinking for a redesign shares the 48,000-token budget. A cut-off reply is now asked again once with 96,000 (the models allow 128K). `revintel/llm` raises `CutOff` (still a SystemExit, so other callers behave as before), and the gateway call waits up to 30 minutes, since it isn't streamed
- The chat's "That change didn't go through" message showed the job's last three log lines run together and cut mid-word, which included the echoed request. It now shows only the error line

---

## 2026-12-04 — Brad's theme: every button is the same red (v2.42.2)

### Changed
- Brad's theme: secondary and ghost buttons (Test, Edit, Log, Refresh from the org, Full screen, Add files, …) now look like the primary ones, red with cream text. The cream secondary and bare ghost buttons were hard to see. The colours are `!important` so buttons that colour themselves inline (Delete's red text, Close the Loop's gradient) match too, and link buttons get the same height as the rest. Light and dark themes are unchanged

---

## 2026-12-04 — Next data apps: QueryBoundary children must be a function (v2.42.1)

### Fixed
- A Tableau Next data app could publish and then show "This app failed to render. f is not a function", in the org and in AIO's live view (Brad's Mizzou retention app). The page passed `<QueryBoundary …><Visual /></QueryBoundary>`, but QueryBoundary calls its children, so they must be `{() => <Visual />}`. The server's build check doesn't render the page, so nothing caught it. AIO's reference only showed `…` there; it now shows the function form, and `check_app` flags an element child, so Claude fixes it before publishing. Revising an app that has the problem (any feedback in the page's chat) fixes it the same way

---

## 2026-12-04 — Agentforce observability demo data, and service demos without accounts (v2.42.0)

### Added
- **`python3 -m agentobs demos/{slug} facts|plan|apply|refresh|redate|verify|reset`**: synthetic Agentforce sessions for one deployed agent in the SDO Agentforce Observability QBrix objects, so Agentforce Studio's Analytics and Optimization dashboards tell a deliberate story. Quality is pre-baked per moment: an intent tag plus a Quality_Score 1-5, from archetypes in `demos/{slug}/obs_config.json`. `plan` prints quality by subagent and intent, the escalation rate and the trend. `redate` keeps the stored end times in step with the formula start times before a demo. First load: CFA Institute's GCC Service Agent on the Tableau Next & Slack org, 405 sessions over 90 days (deferral and refund exceptions Very Low and mostly escalated; exam, membership and account requests High)
- CLAUDE.md Known Pitfalls: QBrix formula timestamps and stuck streams, deletes needing a UI Full Refresh, publishing a minimal Agent Script service agent

### Changed
- `serviceinsights seed`: `"accounts": 0` loads cases with no account (individual members); the permission-set step checks for an existing assignment first (the CLI returned an empty error for a duplicate)

---

## 2026-12-04 — The Rev Intel tests run together (v2.41.3)

### Fixed
- **The Rev Intel test files broke each other in one run.** `revintel.config` reads `REVINTEL_DEMO` once, at its first import, and each test file wrote its own temp config and set the variable, so whichever imported first won (all 18 test files in one process crashed while loading: `roll` saw a config without `SEGMENTS`). They now share one fixture, `tests/revintel_demo.py`, imported before `revintel`. All 247 tests pass in one process, and each file still passes alone

---

## 2026-12-04 — Rev Intel works on a fresh clone (v2.41.2)

### Fixed
- **`revintel` imported its name lists from `sales_insights_data_gen.py`, a file that was never committed.** On any fresh clone `plan`, `apply`, `roll` and the rest failed with "No module named 'sales_insights_data_gen'"; it only worked where that untracked file happened to be in the folder. The 40 first names and 34 last names now live in `revintel/names.py` (same lists, same order, so seeded demos generate exactly as before)

---

## 2026-12-04 — Roll ahead to a demo date (v2.41.1)

### Added
- **`python3 -m revintel demos/{slug} roll --date YYYY-MM-DD --allow-future --apply`** plays the days up to a demo date ahead of time (run it the day before). Deals due by then close now with their future close dates and activities are dated up to the demo, so until then the numbers run ahead of the calendar. The dry run adds a "lands after today" line (closes, close-date moves, activities). Without `--allow-future`, a future `--apply` is still refused. Tests: `python3 -m unittest tests.test_revintel_roll`

### Changed
- `.gitignore` covers local tool files (`.claude/settings.json`, `.vscode/`, `.sfdx/`, `.playwright-mcp/`, `aio_launcher.log`, `mcp-servers/`) and the Tableau Knowledge SE kit

---

## 2026-12-03 — Service Insights in the Web UI: Deploy and Configure (Advanced) (v2.41.0)

### Added
- **Deploy Service Insights page** (`/deploy-service-insights`, sidebar → Skills and a homepage card): pick a connection, Check org, Deploy with the 7-phase tracker and log, the finish-in-the-UI items, Remove. Same flow as Deploy Sales Insights; a reload during a deploy reconnects to the job
- **Configure Service Insights page (Advanced)** (`/configure-service-insights`): create or pick a demo (org through the Salesforce CLI, optionally a Rev Intel demo whose accounts the cases go on, customer and products), Plan (read-only dry run with the story check and preflight), Load, Verify, Refresh, and Delete / Remove / Restore paused Case flows. Writes ask for confirmation first

### Changed
- Deploy Sales Insights and Deploy Service Insights share one template (`insights_deploy.html`, per-product text in `app.py` `INSIGHTS`) and the `/api/<kind>-insights/profiles|run|job` routes. The Sales page's URL, behaviour and saved connection are unchanged
- The Ask Claude assistant knows both new pages

---

## 2026-12-03 — Deploy Service Insights to any org, and seed real service history (v2.40.0)

### Added
- **/deploy-service-insights** (`python3 -m serviceinsights check|deploy|status|reset --profile <key>`): the 3 Service Insights dashboards (Cases, Omni-Channel, My Service Performance; 46 vizzes, 95 calcs, 29 metrics) on any org with Data Cloud, backed by 14 Ingest API streams of snapshot data. Dates move to the deploy week (whole weeks, so weekdays hold), and the presenter's rows become the deploying user's, so My Service Performance shows their own numbers. First deploy to AIO Dev: every widget `Ok`, all 29 metrics return data, and the story metrics match the source org (CSAT 4.42, handle time 12.86 min, wait 0.18 h, utilization 68.1%)
- **`python3 -m serviceinsights snapshot demos/{slug}`** (maintainer, read-only): the seeded org's DMOs → `serviceinsights/package/data/` (0.4 MB gzipped), with generic case subjects instead of the customer's product names
- **/seed-service-insights**: the command for the seeder added in v2.34.8

### Changed
- `salesinsights/deploy.py` takes a `Product` (names, package, source-org guard, data source, viz API version), so Service Insights reuses the whole engine. Sales Insights' behaviour and checkpoints are unchanged
- `salesinsights/capture.py` follows metric filters (Service Insights' Cost to Serve filters on a calc the trace missed). The Sales package is unchanged

---

## 2026-12-03 — Rev Intel agentic demo: one shared Revenue Intelligence model per org, refreshed by every roll, prompts in the walkthrough (v2.39.0)

### Changed
- **One Revenue Intelligence model per org, not one per customer.** `revintel agent-model --apply` now:
  - loads the demo into the org's **Revenue Intelligence** model, kept in its own workspace of the same name, on seven `aio_ri_*` streams
  - deletes the rows that aren't the current demo's, so the model is always the customer being demoed
  - pushes this demo's business preferences
  - looks up the model, workspace and streams in the org by name, so another demo or SE reuses them; a model on older columns is rebuilt under the same label
  - enables the model for agents (`agentEnabled`)
- **`roll --apply` and `refresh` reload the model and re-ask the questions** when the demo has one. The model's CRM tables change with a roll, and EAM's with a refresh.
- **The questions are asked as the people in the demo.** Ely East (rep) asks first: no next step, the deal, cases, peers, whitespace, under-penetrated accounts. Then Elliot Executive (leader): pipeline, bookings, where churn is worst, why, counter-trend, forecast, win rate. A business preference maps "my deals" to the rep and "my team" to the leader's team.

### Added
- **Walkthrough section "Tableau Next Concierge prompts"** (Ask / Expected response) with the answers `agent` captured; anything that missed is flagged to check before the demo.
- CLAUDE.md Known Pitfalls: error 11002 "not currently indexed" from an Agentforce Studio analytics agent means the org needs Data Cloud Setup → Feature Manager → **Data Q&A Indexing and Semantic Enrichments** enabled; giving users access to a new agent.

---


## 2026-12-04 — Customer Q&A in the Web UI (v2.38.0)

### Added
- **Customer Q&A page** (homepage card and nav, `/customer-qa`). The /customer-qa skill no longer needs Claude Code: enter the company and website (logo, color and fonts are found; pick another palette color or type one), paste or upload the questions (transcript, doc, PDF, slides), choose the comparison, the names to keep off the page and the look. **Draft** writes every card with its sources and check warnings, **Revise** changes only what you ask, **Build** shows the HTML page in the browser with Open and Download links, and **Publish** / **Remove** put the same page on Tableau Cloud or take it off (only what it published). Long steps run as background jobs, and a reload reconnects to them.
- **`customer_qa.py draft`**: Claude pulls the questions out of whatever was pasted, AIO searches and keeps only help.tableau.com / help.salesforce.com pages, reads the top two per question (Salesforce Help pages in Chromium, since they're script-only), Claude writes the spec from those excerpts only, and the check runs with one fix round. `--feedback` revises against the saved research. The SE's company, comparison, names and look always override Claude's.

### Fixed
- The HTML picture check treated Playwright as always available (`deps.browser_ready()` returns a dict).

## 2026-12-03 — /customer-qa: answer a customer's questions on one branded page (v2.37.0)

### Added
- **/customer-qa.** Paste, describe or upload a customer's questions (a call transcript works) and get one branded page: each question is a card that opens to the answer, a side-by-side checklist (✓ / ✕ / ◐) and optional mini charts. Output is a standalone HTML file anyone can open offline, and optionally the same page as a Tableau Cloud data app. Engine `customer_qa.py`:
  - `brand` reads the company's site: the logo, the main color from the logo's own pixels (site CSS often leads with plugin colors), a palette and the fonts.
  - `check` enforces the tone rules SEs asked for: no people's names on the page (`exclude_names`), outcome badges instead of grades ("Covered", not "Partly true"), no offers of work unless asked.
  - `build` writes a fixed Q&A dataset, the HTML and a picture; with `--profile --project` it publishes a datasource and the data app, and refuses to overwrite same-named content it didn't create. `remove` deletes only what it published.
- **Cloud data app runtime:** `app.cards` (expandable cards with a verdict badge, summary chips and Open all; `single` makes it an accordion; `quoteMarks: false`), and `AIO.start` takes `font` and `logo` (the logo is packaged from `demos/{slug}/data_app_logo.<ext>`).

---


## 2026-12-03 — Data apps are designed fresh every time, after Claude asks about the look; CLI sign-in on intercepted output (v2.36.3)

### Changed
- **No more Coeur Mining in other customers' apps.** Every Tableau Next data app shipped AIO's `SiteMap` component (terrain, an open pit, waste dumps, haul roads, trucks), and a build whose data had positions was told to "include a site map section", so Brad's University of Missouri retention app drew a mine site. The component is gone (`assets/next_sitemap.tsx`), the page can't import it, and when a map suits the app Claude draws its own in the page, designed for the subject (`next_reference.md` "Your own visuals"; the page may now use the SDK's `useQuery`, `ChartCard`, `QueryBoundary`, `Skeleton`, `useContainerWidth`). The Describe it data model prompt's only worked example was the Coeur haul-truck scenario, which shaped other customers' data like a mine (halls as parking spots, "walk time" as haul transit); it's now a neutral example with "design for this customer's own world", a layout only when a map is asked for or place matters, and the SE's current values and goals as facts.
- **Claude asks 3-4 design questions before a build** (Data Apps, Next and Cloud): Build first sends the brief and the files to Claude (`POST /api/data-apps/<platform>/questions`, `common.design_questions`, about 5 s), which asks what the brief leaves open about the look: colors (the customer's real ones), light or dark, imagery and style, what the first screen leads with. Each question has tailored options and a box for the SE's own answer; "Build with these choices" sends them as `design`, and `common.design_brief()` adds them to `--ask`, which both the data design and the app writer read. A changed brief, customer, data or file list asks again; if Claude can't be reached the build goes ahead without them.

### Fixed
- **"Load it from the org" failed with "Couldn't get a sign-in link from the Salesforce CLI (no URL)"** on Brad's machine, where the CLI's output lands on stderr behind `[stdout-intercepted]`. `dataapps/embed._sf()` (data app pictures, live preview, walkthrough pictures) parsed stdout only. It, `revintel/apply.py`, `crma_refresh.py` and the Rev Intel org list now use `org_bootstrap.cli_body()` / `cli_text()`.

---


## 2026-12-03 — Tableau Next data apps check for the data app tools before doing any work (v2.36.2)

### Fixed
- **A "Describe it" build loaded the data, built the model and had Claude write the app, then failed at the draft with `Tool not found: create_data_app`** (Brad). The org's Tableau Next MCP server lists the data app tools only once Setup → Tableau Next Features → **Data Apps (Beta)** is on, and there's no API for that toggle. `dataapps.next.require_data_app_tools()` lists the MCP tools first and stops in seconds with that instruction: at the start of every Next build and revise, and before Describe it designs any data. The data a failed run already loaded is reused on the next run. A tools list that errors or is paged doesn't block the build.

---


## 2026-12-03 — The data app page asks for one brief and gets out of the way once the app exists (v2.36.1)

### Changed
- **Data Apps (Next and Cloud): one text box instead of two.** "What should the app show?" (Describe it) and "What should the app answer?" (step 3) asked nearly the same thing, and SEs put their goals in the second one. Step 2 "What to build" now has the data, one brief (required for Describe it: who uses it, the problem, the numbers that matter; optional on existing data) and the files right under it, so they're attached before the data model is designed. Describe it's preview is a secondary "Preview the data model first".
- **Step 3 "Publish"** holds the workspace or project and the Build button (Describe it says AIO creates the workspace).
- **Once the app exists, steps 1-3 fold into one line** ("Built from: connection · data · workspace", with "Change the setup or rebuild"), so the app and the chat are at the top. It stays open if the SE unfolds it, until the next build finishes.

---


## 2026-12-03 — Rev Intel agentic demo: the team's data as a Tableau Next model for Concierge (v2.36.0)

### Added
- **`revintel <demo> agent-model [--apply|--reset]`** builds a Tableau Next model of one sales team's Revenue Intelligence data for Concierge. It has seven Ingest API tables, read from CRM (the demo's own deals) and from EAM's `AD_Accounts` dataset:
  - Deals, with the win-likelihood fields
  - Deal Products, marking products dropped at a won renewal and their churn
  - Support Cases
  - Activities
  - Quota Attainment
  - Account Health: engagement, health, cluster and peer averages
  - Account Whitespace

  It also has 19 calculated measures and 8 metrics. Business preferences are written from the story and pushed through the MCP on every apply. Re-run `--apply` after `roll`; a changed column rebuilds only that stream and the model.
- **`revintel <demo> agent [--sdm] [--only] [--list]`** asks the talk track's questions to Concierge and saves the answers to `out/agent_{sdm}.json`. The questions cover where churn is worst, the dropped product, the featured deal and its signals, peers, whitespace, the counter-trend, the forecast and win rate. Each answer is checked for the names the story expects, and refusals count as misses.
- **Results on the Osmose demo (Tab Next & Slack org): 13 of 13 answered**, against 5 of 11 on the org's Sales Insights model. Sales Insights went wrong for three reasons:
  - it reads every team in the org, so another demo's rep topped "lowest win rate"
  - Data Cloud stores a blank Next Step as `''`, so "no next step" found nothing
  - it has no EAM peer or whitespace data
- Skill step 12 (`/update-rev-intel`), CLAUDE.md Known Pitfalls (blank CRM text is `''` in Data Cloud; what CRM Analytics Metadata Bridge does and doesn't do). Tests: `python3 -m unittest tests.test_revintel_agent`

---


## 2026-12-03 — Service Insights: real service history in an org, and the package capture (v2.34.8)

### Added
- **`python3 -m serviceinsights seed demos/{slug} facts|plan|apply|refresh|verify|reset|remove|flows-restore`** loads a story into the org's real Service Insights (Cases, Omni-Channel, My Service Performance). Cases go into CRM (`Case.Demo_Case_ID__c = svc-{slug}-…`, on a Rev Intel demo's accounts when `revintel_demo` is set, otherwise any accounts). Agent Work, presence, case history, emails and CSAT surveys can't be created with history over the API, so they go through 9 `AIO_Svc_*__c` custom objects, SalesforceDotCom streams and mappings onto the standard DMOs, the SDO Agentforce Observability QBrix pattern. `plan` is a read-only dry run: it generates the data, checks the story with `signal_verifier` (redrawing a miss) and runs a preflight (storage, Case triggers and flows, Set Audit Fields). `apply` pauses the org's Case-triggered flows only while the cases load and restores their exact versions. `reset` and `remove` delete only one demo's rows. First load: Osmose on the Tableau Next & Slack org (`demos/osmose_service/service_config.json`), with 3,532 cases and 26k service rows; Average CSAT 4.55 → 4.17 over Jul–Nov, with Chat × Complex functionality the deepest drill and Phone the counter-trend
- **`python3 -m serviceinsights capture --from <dir>`** (and `mappings`) turns the 3 Service Insights dashboards into a portable package (46 vizzes, 94 calcs, 29 metrics, 19 joins) with a data contract keyed by DMO that names each field's CRM source. This is groundwork for a CSV-backed deploy like Sales Insights

### Changed
- `salesinsights/capture.py`: the join hub and logical-view bridges are parameters (the Sales package is unchanged)
- CLAUDE.md Known Pitfalls: the DMO mapping API, CRM streams taking only `Id` as primary key, SDO Case flows rewriting inserted cases, queues that can't own Cases, PermissionSet element order, finding a bulk job's failed rows

---

## 2026-12-03 — Long "Describe it" names no longer break the data stream (v2.34.7)

### Fixed
- **Data stream creation failed with 400 INTERNAL_ERROR "Unable to create a data-stream … Please try again"** (Brad, University of Missouri). "Describe it" slugs are the company plus 40 characters of the description (up to 48), the connector schema took the slug as is, and Data Cloud names the stream `{connector}_{schema}_{HASH8}`: here 80 characters (the longest that ever worked was 68). The retry then made the name longer. `builder.short_schema_name()` keeps slugs of up to 32 characters as they were and shortens longer ones to 25 characters + a hash of the whole slug; the retry name is capped at `SCHEMA_NAME_MAX` (40). Tests: `python3 -m unittest tests.test_schema_name`

---

## 2026-12-03 — "Describe it" designs the data from step 3's text too (v2.34.6)

### Fixed
- **Step 3's "What should the app answer" only reached the app, not the data.** Brad wrote "retention is 92.3%, the goal is 95%", but the data model was designed from the description and files alone, so the app could draw a 95% goal over a rate that wasn't 92.3%. `scenario.design()` now gets that text too, with its current values and goals as facts the data must match. The saved data model is reused only when the description, the step 3 text and the attached files (`context_sig`) are all unchanged; before, new text or files on a rerun reused the old model.

---


## 2026-12-03 — AIO finds the Claude gateway on rollout installs that use a token helper (v2.34.5)

### Fixed
- **AIO didn't see the Salesforce Claude Code rollout on newer installs** (Brad). Those installs keep no `ANTHROPIC_AUTH_TOKEN` in `~/.claude/settings.json`: Claude Code gets a fresh token from the top-level `apiKeyHelper` command and adds `ANTHROPIC_CUSTOM_HEADERS` to each call. AIO only looked for the stored token, so it fell through to a pasted key (here a refused `sk-ant-oat…` token). `claude_credentials` now runs `apiKeyHelper` when there's a gateway URL and no stored token (cached for `CLAUDE_CODE_API_KEY_HELPER_TTL_MS`, 5 min default, like Claude Code), and every gateway call sends the custom headers (`gateway_headers(cred)`). Tests: `python3 -m unittest tests.test_claude_credentials`
- Setup's "How to get your key" links the Salesforce Claude Code installer instead of saying "install the rollout".

---


## 2026-12-03 — Remove a saved Claude key from the page, and no more `claude setup-token` instructions (v2.34.4)

### Fixed
- **A saved Claude key couldn't be removed or replaced.** The Claude box offered "Use a different key" only when the credentials came from Claude Code, so an SE stuck on a saved subscription token (`sk-ant-oat…`, Brad) saw the warning and only a Test button. A saved key now shows **Use a different key** and **Remove saved key** (`POST /api/chat/remove-key` deletes `anthropic`, `bedrock` and `ai_preference`, and AIO falls back to Claude Code's credentials if this Mac has them).
- **Setup told SEs to run `claude setup-token`,** which makes exactly the subscription token v2.30.5 refuses. Setup (wizard and AI card), Connections and QUICK_START now say: use the Salesforce Claude Code rollout (nothing to paste), or an Anthropic API key (`sk-ant-api…`) from console.anthropic.com.

---

## 2026-12-02 — Claude subscription tokens are caught instead of retried (v2.30.5)

### Fixed
- **Data app "Describe it" kept retrying a rate limit even though Test passed.** The key saved in AIO was a Claude subscription login token (`sk-ant-oat…`), not an API key. Anthropic refused it for Opus and Sonnet with 429 `rate_limit_error` "Error" on every request, even a 5-token one, with no rate-limit headers. Test passed because it only tried Haiku, which the token could use. Now:
  - `revintel/llm.call` stops at once on a 429 for a subscription token with no rate-limit headers, and says to use the Salesforce Claude Code rollout or an `sk-ant-api…` key. A 429 that carries rate-limit headers is still waited out.
  - **Test** tries every model AIO's tasks use (Haiku, Sonnet, Opus) and names the first one that fails.
  - Setup refuses to save an `sk-ant-oat…` token, and the Claude box shows a warning when one is in use (`claude_credentials.is_subscription_token`, `describe()["warning"]`).

---

## 2026-12-02 — A Claude key too small for the step stops at once instead of retrying for 6 minutes (v2.30.4)

### Fixed
- **Data app "Describe it" retried a rate limit 5 times and then failed** (`Error code: 429 … 'rate_limit_error', 'message': 'Error'`). AIO was on a direct Anthropic API key whose output-tokens-per-minute limit is below the 48,000 the design step asks for. The API counts `max_tokens` against that limit up front, so the request could never fit. `revintel/llm.call` now reads the key's limit from the 429 (`anthropic-ratelimit-output-tokens-limit`) and, when it's below the request, stops at once and says to use the Salesforce Claude gateway (the Claude Code rollout). Other rate limits are still waited out.

### Changed
- **Setup → AI Configuration** notes when AIO is using a direct Anthropic API key rather than the Salesforce gateway, since such keys pass Test (5 tokens) but can be refused on the big steps.
- CLAUDE.md Known Pitfalls: Salesforce CLI output that isn't clean JSON (plugin warnings, `[stdout-intercepted]`), and direct API keys refused on every retry.

---

## 2026-12-02 — Automatic setup gets past the MCP server check on intercepted CLI output (v2.30.3)

### Fixed
- **"Create AIO's apps in your org — 'str' object has no attribute 'get'"** after updating an existing app. Where the Salesforce CLI's output is intercepted, a `[stdout-intercepted]` tag sat in front of the REST reply's JSON body, so `_sf_rest()` returned the body as text and the MCP server check failed on it. The tag is now stripped from CLI output, the REST body is decoded as the first JSON value after the headers, and `ensure_mcp_servers()` really never stops setup: a reply it can't read marks the MCP servers failed, with the reason, and setup carries on.

---

## 2026-12-02 — Automatic setup reads the CLI's answer from stderr too (v2.30.2)

### Fixed
- **v2.30.1 didn't fix the login error on every machine.** Where something intercepts the Salesforce CLI's stdout (the output shows `[stdout-intercepted] {…}`), the CLI's JSON answer arrives on stderr. `org_bootstrap._sf()` now reads stderr when stdout has no answer, and `_sf_rest()` finds the HTTP status line on either stream, even with the `[stdout-intercepted]` prefix on the same line.

---

## 2026-12-02 — Automatic setup reads the CLI's answer past plugin warnings (v2.30.1)

### Fixed
- **Automatic setup stopped at "Log into Salesforce" even though the login worked** (`sf org login web failed: AccessibilityVisionExpert: no reviewers loaded for maturity level >= GA …`). A Salesforce CLI plugin on the SE's machine printed warnings before the CLI's `--json` output, so the whole output didn't parse as JSON. `org_bootstrap._sf()` now finds the CLI's JSON object past any text around it (`_json_body`), and `_sf_rest()` finds the HTTP status line even when warnings come first. Clean output is read as before.

---

## 2026-12-03 — The last touch sits outside the overdue window (v2.34.4)

### Fixed
- The logged call that gives the featured deal a last activity was still counted as overdue by the Inspector (Overdue Activities read 2). The dataset flags any past-dated activity from the last ~22-28 days as overdue, whether a task or an event and whether completed or not. `touches` now dates the call 31 days back (`last_touch_days`) and moves an existing, more recent one.

---

## 2026-12-03 — The featured deal's last touch is a logged call, not a completed task (v2.34.3)

### Fixed
- The completed task `touches` logged so the opportunity has a last activity made the Inspector's Overdue Activities read 2: Activity2 flags a Task that was completed after its due date, within about three weeks, as overdue. `touches` now logs the call as an **Event** (Events aren't flagged) and removes the earlier completed-task version.

---

## 2026-12-03 — The Inspector fix patches every copy of the component (v2.34.2)

### Fixed
- `inspector-fix` patched `Account_Inspector`, but the Account Health & Upside Signals page's Inspector is a separate copy, `Account_Inspector_Leads` (and a third, `Account_Inspector_with_Predictions`), so "Days Since Last Activity" still read "–" there. It now patches every copy that has the unnamed column (the Inspector now reads 63 days for the featured account) and deploys at the API version the components were retrieved at: a rewritten `package.xml` at 62.0 rejected `useExternalFilters`.

---

## 2026-12-03 — Fix: `cases.mine()` (v2.34.1)

### Fixed
- `touches` and `cases` count only the cases they created: a Service Insights demo that adds cases to the same accounts tags them with `Case.Demo_Case_ID__c`, and `cases.mine()` leaves those out. The v2.33 and v2.34 commits called it without including the function, so `touches` failed on a clean checkout; this adds it.


## 2026-12-03 — The win-likelihood model's inputs on the open deals, and keeping them current (v2.34.0)

### Added
- **`ed-fields --values [--apply]`** (Web UI: **Fill the fields on open deals**) writes the deployed model's inputs on every open demo deal: the fields `ed-fields` created, plus the existing SDO fields it reads (Competitor, Contract Terms, Discount %, Lead Source, Exec Meeting, Interactive Demo, Project Budgeted, ROI Analysis). Story-consistent: the featured renewal reads Dopple Ganger, compete team not engaged, an expired quote, no decision-maker meeting and an unconfirmed timeline. Without them the record-page prediction lists them under "Data Alerts".
- **`ed-fields --refresh-counts [--apply]`** (Web UI: **Refresh model inputs**) recalculates the two counts AIO stores, Activities Last 30 Days and Account Wins Past Year, from the org's real tasks, events and closed deals. A formula can't count related records, so these go stale; **`roll --apply` runs it**. Days Since Last Activity is a formula and ages by itself.
- `touches` logs a completed call on the featured renewal (`last_touch_days`, default 22): `Opportunity.LastActivityDate` counts only closed activity, so with only the open overdue task the deal had no last activity and the model's Days Since Last Activity was blank.
- A "None" value on the Competitor picklist, because the training data has it as a value, so a deal with no competitor isn't "missing".

---

## 2026-12-03 — Einstein Discovery: one dataset, the Opportunity fields, and the Inspector fix (v2.33.0)

### Added
- **`revintel ed-fields [--apply]`** creates the Opportunity fields an Einstein Discovery win-likelihood model needs and its record-page panel reads: Compete_Team_Engaged__c, Quote_Status__c, Decision_Maker_Met__c, Timeline_Confirmed__c, Account_Wins_Past_Year__c, Activities_Last_30_Days__c and Days_Since_Last_Activity__c (a formula), plus four values on the Competitor picklist (Dopple Ganger Inc., PoleVision Analytics, GridSight Systems, Keystone Asset Software). A new field has no field-level security for anyone, so access goes through the `AIO_Demo_Field_Access` permission set, assigned to the running user and the walkthrough's rep and leader. Web UI: **Preview / Create Opportunity fields**.
- **`revintel inspector-fix [--apply]`** fixes the EAM Inspector's "Days Since Last Activity", which read "–" on every account. The packaged `Account_Inspector` component's `Activity_Details_1` step left its days-since column unnamed, so Analytics named it `C` while the number widget asked for `DaysSinceLastActivity` (found by capturing the panel's live query response). The fix names the column and averages it (the value repeats on each of an account's activities, so a sum would read 504 days). The original is saved to `out/backups/` first.
- **`ed-dataset --load`** (Web UI: **Load into CRM Analytics**) creates the CRM Analytics dataset `Opportunity_Win_Training` in AIO's own app. It is one flat table, so no recipe join is needed for the Einstein Discovery story.

### Changed
- The loader no longer creates a to-score dataset; a deployed model scores the org's own open deals from the Opportunity fields. `--load` removes the one an earlier version created (`ed-dataset --retire` does only that).
- The `/update-rev-intel` skill (steps 10 and 11), CLAUDE.md (structure and Known Pitfalls: the Inspector's unnamed column, and the Tooling API rejecting the nulls its own GET returns) and the pre-approved commands carry all of it.

---

## 2026-12-03 — The featured deal survives a rebuild: touches, Opportunity 360 and cases in the Web UI and the skill (v2.32.0)

### Added
- **`python3 -m revintel demos/{slug} touches [--apply]`** keeps the walkthrough's featured deal findable from every starting point: an open task on its renewal overdue by more than the Command Center's 12 days, on one of the account's contacts (the Inspector counts overdue activities by contact), a blank Next Step (Revenue Insights → No Next Step), support cases on the demo's accounts and the `IsEscalated` checkbox on the escalated ones. Idempotent. `roll --apply` runs it at its end (the roll rewrites next steps), and **Build everything** and **Roll + add deals** in the Web UI run it before the refresh. Tune with `FEATURED` in the demo config. The walkthrough records its choice in `out/featured.json`.
- **Web UI, Update Rev Intel step 8:** Preview and Deploy **Opportunity 360** (with its record-page filter to copy), Preview and Apply **featured-deal touches**, Preview and Add **support cases**, and **Generate Einstein Discovery data**.
- `QUOTA_OVERRIDES` and `FEATURED` in the demo config template.
- Tests: `tests/test_revintel_touches.py`.

### Changed
- **The `/update-rev-intel` skill** now covers what this session learned: step 4's touches and why each screen needs them (what Overdue Activities, the Inspector, No Activity and No Next Step actually count), the walkthrough and screenshots (step 8), Opportunity 360 and its per-app record-page assignment (9b), the Einstein Discovery data (10), and the commands pre-approved in its header.
- CLAUDE.md: the project-structure entries and Known Pitfalls for the above (the Inspector's contact grouping and `IsEscalated`, No Activity vs No Next Step and the current-month period, the Commit Calculator's Best Case filter, selecting a row/bar in the screenshots, and the Inspector's "Days Since Last Activity" that still reads "–").

---

## 2026-12-02 — Rev Intel talk track: the Account Management flow, a leader path to the deal, and the Inspector's numbers (v2.31.0)

### Changed
- **Account Management is now three steps** (4, 4b, 4c), following how the screens are used: Where to Sell and select the account (its cluster, and how it compares: win rate, average deal, YTD spend, pipeline, with the live numbers); the Inspector (risk factors and cohort benchmarks, paging through Benchmark, Engagement, Pipeline and Service); then Whitespace and the Cluster Analysis tab, with the account selected in the cluster list.
- **The leader's step 7 uses the No Next Step tab** to find the deal a rep is working that needs attention. "No Activity" counts activity on the opportunity itself, so an overdue task on the opportunity keeps it off that list; No Next Step doesn't.
- **Commit Calculator tip:** set Step 2's Select Deal Category to Best Case. "All" also lists other demos' early-stage deals that have no amount.

### Fixed
- **The Inspector read 0 overdue activities and 0 escalated cases.** It counts overdue activities by *contact* (a task with no contact is dropped) and escalated cases by the `IsEscalated` checkbox (not Status). `cases` now sets the checkbox on escalated cases; `cases --sync-escalated [--apply]` fixes existing ones.
- **Screenshots:** a step can run a sequence of clicks (`clicks`), select an account's row (`select_account`; the Inspector follows the selected row, not the filter), and select a bar in a canvas chart by position (`select_bar`; the Cluster Analysis list's labels aren't in the page).

---

## 2026-12-02 — Einstein Discovery training data for a win-likelihood model (v2.30.0)

### Added
- **`python3 -m revintel demos/{slug} ed-dataset`** writes `out/ed/`: `opportunity_win_training.csv` (3,500 closed opportunities over three years, `Is Won` as the outcome), `opportunity_win_to_score.csv` (the org's open opportunities, same columns, with their Salesforce IDs) and `data_dictionary.md` (each column's Opportunity field, the six new fields to create, and the columns to leave out because they leak the outcome). The outcome is drawn from a known logistic model, so the model Einstein Discovery builds recovers the story: a named competitor (Dopple Ganger Inc. the hardest) with the deal compete team not engaged, an expired quote, no decision-maker meeting and an unconfirmed timeline pull the likelihood down; an engaged compete team, an accepted quote, a confirmed timeline and strong win history at the account push it up. Account wins in the past year is counted from the generated history in close-date order. The featured renewal is set up like the SDO panel.
- `--check` fits a logistic regression to the file and prints the held-out AUC (0.80 on the default data), the strongest predictors and the competitor x compete-team win rates.

---

## 2026-12-02 — Opportunity 360, demo support cases, and a walkthrough that follows the org (v2.29.0)

### Added
- **Opportunity 360**, a CRM Analytics dashboard for the Opportunity record page: a near-copy of the Sales 360 SDO "Opportunity Embedded" dashboard (`revintel/assets/opty360_layout.json`), on the org's real Revenue Insights and EAM data. Four cards about the opportunity's account: Revenue Trend & Forecast with Actual vs Prior Year, Opportunity Pipeline with Top Product Whitespace, Support Cases with the account health score, and Engagement (win rate, recent activity, activities, days since the last touch). It shares its queries with Account 360. `python3 -m revintel demos/{slug} opty360 [--plan] [--account "Name"]`. On the Opportunity page the component's filter is on AD_Accounts with `$AccountId` (filtering Opportunity2 would hide the account's other deals). The gauges run 0-100 because their colour bands are 33 and 66 in their own units.
- **`revintel cases`**: support cases for the demo accounts so the Support Cases cards tell the story. The culprit teams carry more open and escalated cases, the counter-trend team has none escalated, and the featured account gets two escalated, one working, one new. Dry run unless `--apply`; `--reset --apply` rebuilds.
- **`QUOTA_OVERRIDES`** (`{"ely": {"2026-12": 1200000}}`): a month whose renewal ATR spikes no longer sets a quarter's quota the rep's pipeline can't approach (a $6.0M quarter against a $3.0M pipeline, with a What If slider that stops at 100K).
- Screenshot steps can open an app first (`app`), because record pages are assigned per app.

### Changed
- **The Rev Intel walkthrough reads the org's current deals.** Stage, close date, owner, amount and next step come from the org (read-only), and deals added by `add` are included, so its numbers match the dashboards after a Roll or Add. Before, it used the load-time plan: "7 open deals" and "$618K in commit" against a dashboard showing 6 and $-.
- **Talk track: the drill from the Sales Rep Command Center to the account.** Step 3 is "Which deal needs my attention?" (Overdue Activities, then View, then the deal) and 3b is "Act on it with the whole account in view" (Opportunity 360 on the record). It appears when the featured deal has an overdue task; otherwise the old step is used.

---

## 2026-12-01 — Account 360 for the Account record page (Update Rev Intel) (v2.28.0)

### Added
- **Account 360**, a CRM Analytics dashboard for the Account record page, on the org's real Revenue Insights and EAM data. It's a near-exact copy of the Sales 360 SDO "Account Embedded" dashboard: the same pages, cards, positions, styles and link tabs (`revintel/assets/account360_layout.json`). Every number, sentence and chart is read from the account's own records instead of typed-in values.
  - **Revenue**: Closed Won in the last 12 months vs the 12 before. Tabs: Revenue Forecast (won by quarter plus a 4-quarter forecast band) and Products.
  - **Open Pipeline**: open amount, and new pipeline this quarter vs last. Tabs: Propensity to Buy (products the account has never bought, ranked by the share of same-industry accounts that bought them) and Neglected Opportunities (open, no activity in 10+ days).
  - **Engagement Score**: EAM's score and band, and activity in the last 30 days vs the 30 before. Tabs: Support Cases (open, sentiment, escalated) and Account Activities.
  - The pills turn green or red with the direction. It follows the record through the component's filter on AD_Accounts.
- **Deploy Account 360** and **Preview Account 360** buttons in step 8 of the Update Rev Intel page, with the embed settings and a copy button for the filter. On the command line: `python3 -m revintel demos/{slug} account360 [--plan] [--account "Name"]`, and `/update-rev-intel {slug} --account360`. It goes in AIO's own app (AIO Account Insights), updates in place, and changes no data, recipes or Data Sync.
- **The Rev Intel walkthrough gets a record-page step** once Account 360 is deployed: "5. The whole account on its record page", on the walkthrough's featured account, with numbers read live from the dashboard's queries. The leader's steps are now 6–9.

### Fixed
- `requirements-known-good.txt` now lists Playwright, so its test passes again.
- Data app reference: on a `soql` query a true/false field takes `match`, not `in` (the UI API rejects `in` on a Boolean).

---

## 2026-11-30 — Update Rev Intel: continue an existing demo (v2.27.3)

### Added
- **"Continue an existing demo"** at the top of step 1 on the Update Rev Intel page. It lists the Rev Intel demos in `demos/` (customer, folder, org, plan date). Picking one loads the demo's saved answers into the whole form, so you don't re-type the customer or use case to roll a demo forward. For Roll forward, Add deals or a refresh, picking the demo is all you need; then go to **Keep the data moving** in step 8. Demos built from the command line (a `config.py`, no saved answers) are listed too, and their roll and refresh work the same.

---

## 2026-11-30 — Home's "add a connection" links open the right Setup step (v2.27.2)

### Fixed
- **"Add a Tableau Cloud connection" (and "Add a Salesforce connection") on Home** opened the top of the whole Setup wizard. Now they go to `/setup?add=tableau` or `/setup?add=salesforce`.
  - That platform's card is highlighted, with a hint, and the name field is ready.
  - Name the connection and press Enter to go straight to the Tableau Cloud (or Salesforce) step.
  - The Connections page's "Run Setup to add one" links do the same.

---

## 2026-11-30 — Clear message when Restart can't reach AIO (v2.27.1)

### Fixed
- **"Restart failed" when AIO wasn't running.** Pressing the sidebar Restart on a page whose server had already stopped (its Terminal window closed, or AIO relaunched) used to wait about 40 seconds and then report a failed restart. The restart itself had never failed: all 37 restarts in the log brought a new server up. Now the page checks right away and says "AIO isn't running… open AIO Builder" in under a second.

---

## 2026-11-30 — Brad's theme: "Espresso & Monza" (v2.27.0)

### Added
- **A third Web UI theme, Brad's**: coffee, Italy and F1, built to be gentle on the eyes for anyone dark mode gives migraines.
  - **Easy on the eyes:** a crema page and latte cards instead of pure white, and espresso text instead of black. Text contrast is softer (12.9:1 against light's 16.9:1) but every colour still passes accessibility contrast checks (all at least 5.8:1). The sidebar is a warm caffè-latte tone, not a dark slab. Nothing loops, pulses or glows, and the cards don't tilt on hover.
  - **The flavour:** a Rosso Corsa accent, a thin Italian tricolore along the top of the sidebar, condensed motorsport-style headings, a red kerb on the current page in the menu, and racing-line progress bars. A finished build ends on a small sepia chequered flag and "🏁 Chequered flag!".
- **Theme picker.** The theme button now opens a menu (☀️ Light, 🌙 Dark, ☕ Brad's) with the current theme ticked. The choice is remembered.

---

## 2026-11-30 — Screenshot browser arrives however AIO was updated (v2.26.2)

### Fixed
- **Pictures no longer depend on how AIO was started or updated.** The AIO Builder app installs Playwright's Chromium on launch, but the Web UI's Update button and the older `.command`/`.bat` launchers didn't, so pictures were skipped on those copies. Now the first walkthrough picture, data app picture or Rev Intel screenshot downloads it when it's missing (`deps.browser_ready()`; about a minute, ~600 MB, one time). After that the check takes under a second.

---

## 2026-11-30 — Claude rate limits are waited out (v2.26.1)

### Fixed
- **A Claude rate limit no longer stops a data app build.** On the first rate limit, the build used to end with "Claude rate limit — wait a minute and try again". Now AIO waits for the time Claude asks for, or 15 s, 30 s, 1 min, 2 min, and tries again, up to 5 times. Each wait is shown in the progress log.
  - If Claude says the limit resets in more than 2 minutes (a usage cap), the build stops right away and says when it resets, with Claude's reason.
  - Applies to data apps (Next, Cloud, Describe it, chat changes) and Rev Intel drafting and research.

---

## 2026-11-30 — Pictures in demo walkthroughs, files for data apps (v2.26.0)

### Added
- **Pictures in every demo walkthrough.** A build's last step now captures the Tableau Next dashboard, the CRM Analytics dashboard and the Pulse demo's workbook (with its Pulse metric tiles), and embeds each in its walkthrough section. The pictures are inline, so the HTML file stays self-contained. My Demos → **Retake pictures** refreshes them. A failed picture never fails the build. CLI: `python3 walkthrough_shots.py <slug>`.
- **Data Apps section in the walkthrough.** Each data app built on the demo (Next and Cloud) is listed with its picture, summary, findings and link.
- **Attach files when building a data app** (Data Apps pages for Next and Cloud, step 3). Add requirements docs, notes, mockups or screenshots (PDF, Word, PowerPoint, text, CSV, images).
  - Claude reads them when it designs the app, when it changes it through the chat, and in "Describe it".
  - Images go to Claude as pictures, for example a layout to follow.
  - The files are kept with the app (`demos/{slug}/data_app_context.json`), so later changes use them too.
- **Screenshot browser in the install.** `playwright` is now a requirement, and installs and updates download its Chromium once (`deps.ensure_browser`). Walkthrough pictures, Rev Intel screenshots and data app pictures and live views all use it.

---

## 2026-11-26 — Tableau Next data apps live in AIO, and pictures (v2.25.2)

### Added
- **Tableau Next data apps run live on the Data Apps page.** Step 4 shows the real app: the org's own build with the Tableau Next components. You can click and filter it as in the org, and every query goes to the org with the connection's token. It isn't embedded: AIO copies the app's build when it takes the picture and acts as the app's host (`dataapps/live.py`). Each request is checked against the same read-only list the org uses. **Full screen** opens it on its own page (`/data-apps/next/live/<slug>`). An app without a current copy shows its picture until you press **Refresh from the org**.
- **See a Tableau Next data app on the Data Apps page.** Nothing outside the org can render a Next app, so AIO now takes a picture of it in the org and shows it in step 4, the way Cloud apps already show their rendered view.
  - AIO signs in through the Salesforce CLI, opens the app and grows the window to the app's full height, so the picture shows the whole page.
  - Every Next build and chat change takes a fresh picture at the end. **Refresh picture** takes a new one any time (about a minute, read-only).
  - CLI: `python3 -m dataapps next shot --slug S` (`dataapps/snapshot.py`). Needs Playwright and a Salesforce CLI login for the org.
  - If the picture fails, the app is still published. The log says why.

---

## 2026-11-25 — Rev Intel walkthrough screenshots, open an existing data app (v2.25.1)

### Added
- **Open a data app you already built** (Data Apps pages, step 1). After you pick a connection, its data apps are listed. **Show app** selects the app's data and opens it in step 4 with its link, findings and chat. On Cloud you also get the rendered page. Before, an app only appeared once you found the data it was built on.
- **`python3 -m revintel <demo> screenshots`** captures each step of the Rev Intel walkthrough as the person in that step and embeds the image under the step (`revintel/screenshots.py`).
  - It logs in as the rep for steps 1–4 and the sales leader for 5–8, because Revenue Insights and the Command Center show the signed-in user's own numbers.
  - It sets filters (both the Revenue Insights and EAM menus), scrolls until lazily loaded sections render, and clicks tabs and tiles.
  - It crops the "Logged in as" banners and closes Salesforce's feature tips.
  - A page showing an access error is reported and not saved.
  - Options: `--only 1,4`, `--headed`, `--list`, `--debug`. Read-only in the org. Needs Playwright (`pip install playwright && python3 -m playwright install chromium`); the project `.venv` has it.

### Changed
- Walkthrough step 3 opens the deal's record page. The Command Center has no opportunity list to find it in.
- The walkthrough saves each step's shot details to `out/shots.json`.

### Docs
- CLAUDE.md Known Pitfalls: the CRM Analytics access a rep and leader need before their dashboards open. That's the Revenue Intelligence license and permission set, CRM Analytics Plus, and the apps holding the datasets. EAM reads from "Customer Insights 2".

---

## 2026-11-25 — Data apps: chat to adjust, site maps, dark theme (v2.25.0)

### Added
- **Chat to adjust a built data app** (step 4 on the Data Apps pages). Type a change ("lead with haul transit", "make South Ridge stand out more") or a question ("why is this tile red?"). A fast Claude call decides which:
  - **Questions** are answered right away from the app's own content (story, findings), with nothing republished.
  - **Changes** run a revise with the recent conversation as context, so "make that bigger" works. AIO checks every query, then publishes. Claude's reply says what it changed, with the link.
  - **"Undo the last change"** (or the button) puts the previous version back and republishes it, without asking Claude again. The last 10 versions are kept.

  The conversation is saved with the app.
- **Live progress** for builds and chat changes: a progress bar, the current step in plain words, an elapsed timer, step badges and an expandable log. A page reload picks up a change that is still running.
- **Dark presentation theme and richer KPI tiles.** Cloud: `AIO.start({theme: 'dark'})` gives a deep slate page with a soft brand glow, dark glass cards, bright chart colors and glowing lines. KPI tiles get a caps label, a value that slides in, a ▲/▼ pill vs N months back (green when it moved the good way, red edge on the tile when not), and a gradient area sparkline. A Sum tile (`sum: true`) leaves the partial current month out. Next: the platform's `dark` theme on `PageShell`, and `KpiTile` with `trendPoints`, `accent` and `insight` (documented in the Next reference).
- **Site maps, drawn as an aerial view of the site:** hill-shaded terrain with scrub (SVG noise filters, no image files or licensing), an open pit with terraced benches and a pond, waste dumps, gravel lots with bays and shop roofs, dusty haul roads that swing round the pit, excavator icons for the loaders, and yellow haul trucks. Everything is seeded, so the same data always draws the same site. The Cloud runtime (`aio.js`) adds `app.map`. It has layers:
  - places shaded by the problem metric, with lot outlines by zone (the culprit lot outlined in red)
  - equipment as markers
  - a generated haul-road network: lot gates and loaders joined by curved roads around a drawn pit. Each route takes the shortest way along the roads, and each road is as thick as the traffic on it and shaded by its average wait
  - a dot per truck (or other moving thing) at its latest position
  - hover tooltips on every layer. A road shows its traffic and the busiest spot → loader routes on it, each with avg haul transit, queue wait, cycle time, fuel and cycles; spots and loaders show their own numbers. A spot lists the trucks parked there now (HT-001, HT-005, …), and hovering a truck shows where it's parked and its last cycle. Each layer takes a `tooltip` field list, so Claude picks what helps for each app. Scenarios with a site layout now include a distance-driven travel time measure (Coeur: Haul Transit). Tableau Next gets the same tooltips (keyboard-reachable too). Adding a measure to a generated dataset reloads the data and rebuilds the semantic model, and the app comes back under the same name.

  Tableau Next apps get the same map from AIO's own `SiteMap` component, which ships with every Next app: lots, pit, roads with traffic, equipment and truck dots, drawn with the theme's colors. `python3 -m dataapps next repackage` republishes a Next app with newer AIO components. Revising a Next app whose draft has expired starts a new draft under the same name, and publishing it replaces the app in place. On a revise, a new app title now renames the workbook; the old workbook this app created is removed.

> Coeur Mining: the Palmarejo map with haul roads, truck positions and route tooltips on both platforms, the dark look, and a question, a change and an undo made through the chat on the Cloud app.

---

## 2026-11-23 — Data apps from a description: AIO designs and mocks the data (v2.24.0)

### Added
- **"Describe it" on both Data Apps pages** (and `python3 -m dataapps <next|cloud> describe`), for when the customer's use case has no data in the org yet. Give the customer and what the app should show:
  1. Claude designs an event-level data model: one row per event (a haul cycle, a ticket, a shipment), with derived dimensions (a loader serves one mineral; a spot sits in one zone), distance costs between things on a site, and positions on a site grid.
  2. AIO generates a year of mock data with the problem built in, and the signal check confirms it landed.
  3. AIO loads the data and saves it as an AIO demo. Next gets a Data Cloud stream, semantic model and metrics in a new workspace, built by the Build Demo engine in a new data-only mode. Cloud gets a new project and a self-healing published datasource.
  4. The data app is built on it, with a site map when things have positions.

  "Design the data" shows the model and the story first, read-only.
> Coeur Mining (Palmarejo): 24 haul trucks, Guadalupe (silver) and Zona Central (gold) loaders, 15 parking spots in 3 lots, about 51,000 cycles. Queue wait climbs at South Ridge Lot, worst for silver, while payload per cycle rises. The signal check passed. Built on both platforms; on Tableau Next the post-build validation passed 10 of 10 and the app passed every query check on the first try.

---

## 2026-11-23 — Data Apps for Tableau Next and Tableau Cloud (v2.23.0)

### Added
- **Data Apps for Tableau Next** (homepage card, `/data-apps/next`, `/data-app`). Pick a Salesforce connection, a semantic model (AIO demos first) and a workspace. Claude designs the app from the data and the demo's story (culprit, drill-down, counter-trend). AIO runs every query against the semantic model, then creates, publishes and deploys it through the tableau-next-pilot MCP's data app tools. If the server's build check finds problems, they go back to Claude to fix. Needs the org's Data Apps (Beta) toggle and the connection's MCP login.
- **Data Apps for Tableau Cloud** (homepage card, `/data-apps/cloud`). Pick a Tableau Cloud connection, a published datasource (AIO Pulse demos first) and a project. Claude writes the app's queries and page against AIO's runtime (`aio.js`: KPI tiles with trends, line / bar / before-and-after / table charts, a filter bar). AIO runs every query through the VizQL Data Service, packages the workbook from the tableau-mcp template, publishes it, and shows how it renders on the page. Needs the site's Allow Packages setting; the build checks and says so.
- **Revise and remove.** "Change something" publishes a new version of the same app from your feedback. Remove deletes only the app. `python3 -m dataapps cloud repackage` republishes an existing Cloud app with a newer AIO runtime.
- **Deep links:** `/data-apps/<next|cloud>?slug=<demo>` opens a demo's app with its connection and data selected.

> Tested on Virgin Voyages: the Next app passed every check on Claude's first try and deployed to VV Demo Analytics. The Cloud app rendered live from the datasource, and a revise through the page passed on the first try.

---

## 2026-11-23 — Rev Intel walkthrough follows the standard demo talk track (v2.22.0)

### Changed
- **The Rev Intel walkthrough's click path is now a talk track**, in the structure of the standard Revenue Intelligence + Tableau Next demo script. It runs Part Zero (Revenue Intelligence on its own), then Part One, a sales rep's day: Command Center → What If → their priority deal → the account in EAM and its whitespace. Then Part Two, the sales leader: team pacing → What should I focus on? (validate-opportunity task) → Best Case → Commit Calculator. Each step has Say / Action / Audience sees. The rep is the culprit lead and the leader is the org's sales leader. The deals and accounts come from the build's data, and the focus step ties back to the story's leading indicator.
- **Optional Agentforce for Analytics prompts**, written for the story (churn by team, at-risk Commit deals, accounts that dropped the churn product), for orgs that have the Analytics Agent on Revenue Intelligence data.

> Osmose: rep Ely East (co-ops), priority deal and account Red River Valley Power Cooperative (O-Calc Pro dropped, $484K renewal open), leader Elliot Executive, Commit Calculator pulls Wabash Prairie Power Cooperative (awaiting PO) and adds Cascade Pacific Power ($5.92M Best Case).

---

## 2026-11-23 — Walkthroughs get a contents table and collapsible sections; Rev Intel rep view (v2.21.0)

### Added
- **Contents table and collapsible sections in every HTML walkthrough.** A contents table with links sits at the top, with Expand all / Collapse all. Click any section heading to collapse or expand it. Printing shows everything. Built in the browser from the page's sections (`walkthrough_nav.py`), so sections added later (Close the Loop, Retry Concierge, Retry Pulse insights) appear in the contents too. All 10 existing HTML walkthroughs were updated (`python3 walkthrough_nav.py`).
- **Rev Intel walkthrough: Sales Rep Command Center step.** After drilling into the culprit lead's team, it shows the rep's own view: log in as the lead, set the Forecasting Type, then Performance Trend (won vs commit, quota gauge) and Pipeline Overview, with the What If Calculator. The numbers come from this build.

> Checked in headless Chrome: the Osmose and Virgin Voyages walkthroughs build their contents (6 sections each) and all sections collapse.

---

## 2026-11-19 — Pulse builds wait for Pulse's AI; Retry Pulse insights (v2.20.2)

### Fixed
- **Pulse walkthroughs had no AI answers** ("Q1: … no useful response after 3 attempts, skipping" for every metric). The build asked Pulse within seconds of creating the metrics, before Pulse could answer; the same questions answered a few minutes later. The build now waits (up to 5 minutes, with a "Pulse is still processing the new metrics… waiting" line) until the first metric answers, then asks the rest.

### Added
- **Retry Pulse insights** on My Demos for Pulse demos: asks the questions again and rewrites the walkthrough. Like Retry Concierge. Don't run it while a Pulse build on the same Tableau site is running: the Tableau sign-in ends that build's session.

- If the server is running older code (no restart since updating), the button says "Restart the Web UI and try again" instead of a JSON SyntaxError.

> Checked live on the Virgin Voyages demo through the route: 6 answers saved and the walkthrough rewritten with its Concierge section intact. The build-time wait itself hasn't run in a build yet.

---

## 2026-11-19 — Story generation works again on the Salesforce gateway (v2.20.1)

### Fixed
- **Build Demo's story step failed with "403 Client Error: Forbidden … us.anthropic.claude-haiku-4-5-20251001".** v2.18.0 started sending the gateway `us.anthropic.`-prefixed model IDs everywhere. The gateway's allow list uses plain names, and it refuses the prefixed Haiku ID ("team not allowed to access model"); the Sonnet and Opus prefixed IDs happened to work, which hid it. AIO now always sends the plain name. Checked live: the chat assistant (Sonnet 5.5), story generation (Haiku 4.5) and Rev Intel drafting (Opus 5.5) all return 200. The Setup Test button never used the prefix, so it passed while story generation failed.

---

## 2026-11-19 — Rev Intel demo walkthrough; quotas step fixed for page-made configs (v2.20.0)

### Added
- **A demo walkthrough for every Rev Intel build** (`{slug}_demo_walkthrough.html`, also listed in My Demos). It's a dashboard click path for Revenue Insights and Einstein Account Management, the same shape as the KnowBe4 click path: open Revenue Insights as the sales leader → the culprit lead's team → the Commit deal to coach on → an EAM account that kept the logo but dropped a product at renewal, with its open renewal → its whitespace → the Commit Calculator on the healthy lead. It also has the team table (who leads what, churn, open and at-risk renewals, story part), what not to show (known template bugs), and a before-the-demo checklist. Deals and accounts are picked from this build's data; Commit / Best Case come from the org's stage mapping. Written by code, not Claude, and regenerated by every Plan and Build (`python3 -m revintel <demo> walkthrough` on its own). **Open demo walkthrough** button in step 8 of the Update Rev Intel page.

### Fixed
- **Build everything failed at the quotas step for every page-made demo** (`TypeError: can only concatenate list (not "tuple") to list`). The quota start date is a list in `config.json` and a tuple in a Python config; the step only handled the tuple. Found on the first full build from the page (Osmose).

---

## 2026-11-19 — Rev Intel reset backs up before deleting (v2.19.2)

### Fixed
- **`reset` deleted with no backup**, though the skill says every destructive step backs up first. It now writes the opportunities, line items, contacts, tasks and events it's about to delete to `out/backup_reset_<date>_*.csv` before deleting any of them, and prints the counts.

> Used live 2026-11-19 to swap the Tab Next & Slack org from KnowBe4 to Osmose: 389 opportunities, 770 line items, 296 contacts, 846 tasks and 127 events backed up, then deleted; 0 left on the pool accounts.

---

## 2026-11-19 — Update Rev Intel checks the story lands before loading (v2.19.1)

### Fixed
- **The named culprit could show the least churn.** A segment's multiplier raises each account's chance of churning, but Revenue Insights shows churn in dollars, and each segment has only a handful of renewals since the signal started. So one large account churning by chance decided the ranking: in the Osmose draft the culprit (co-ops, multiplier 2.5) showed $31K while a "moderate" segment showed $1.26M. `plan` now checks the last 12 months of churn dollars: culprits (multiplier 1.5 or more) must lead, in multiplier order, and the counter-trend must be lowest. On a first build it tries up to 300 seeds (`STORY_SEED_TRIES`, a few seconds) and keeps the first one that lands, or the closest with a warning. The plan log shows the result. The seed is saved to the checkpoint, so later runs regenerate the same data. Demos already in an org keep their seed and aren't redrawn (KnowBe4's plan is unchanged).
- **A crash on some draws:** an account holding only products with no drop weight crashed the generator. It now drops nothing.

> Osmose, plan anchored to 2026-11-19: co-ops $448K, municipal $379K, then the others, investor-owned utilities $0. It also passes for Dec 7, 8 and 9. Dec 1 misses narrowly (municipal ahead of co-ops; both still lead). No tests cover revintel yet.

---

## 2026-11-18 — Update Rev Intel keeps the org's team by default (v2.19.0)

Most Rev Intel demos only need the data made relevant to a new customer, not a new forecasting structure. KnowBe4's custom team was the exception.

### Changed
- **Draft with Claude keeps the team already built in the org.** It finds the last demo loaded in the same org and copies its leader, people, roles, territories, quota settings and pool accounts. Each person keeps their seat, so the click path stays the same, and only the accounts, products, deals and story change. Claude can rename roles to fit the customer.
- **New "Team" choice in step 5** of the Update Rev Intel page: "Keep the team already built in this org" (default) or "Design a new team for this customer". The leader/regions/segments questions only show for a new team.
- `/update-rev-intel` says the same. One org holds one customer at a time with a shared team, so `reset` the previous demo before loading the new one.

> Not yet verified end to end: the first draft with this rule (Osmose) was running at commit time.

---

## 2026-11-18 — Update Rev Intel: build a demo with an all-new team in a shared org (v2.18.5)

Found reviewing an Osmose draft that uses only new fictional users, so it leaves the KnowBe4 demo in the same org alone. Every earlier build reused existing people, roles and a top-level territory, so these paths had never run.

### Fixed
- **A new sales leader gets a role.** `team people` expected the leader's role (`SALES_LEADER_ROLE`) to exist and crashed when it didn't. It now creates the role under the CEO's role (developer name from `SALES_LEADER_ROLE_DEV`, or derived from the name), puts the leader in it, and makes them its forecast manager.
- **New users get the right manager.** Each new user's manager comes from `MANAGERS`, resolved as users are created, so a new leader reports to the CEO instead of failing on a manager that didn't exist yet.
- **A new top-level territory can be created.** A territory with no parent failed in the load. It's now created without `ParentTerritory2Id`.
- **The split-role person is no longer hard-coded.** The load forecast-enabled a user called "alan" (from KnowBe4) and failed for any other demo. It now forecast-enables `EXTRA_TEAM`.
- **`CEO_QUOTA: false` leaves the CEO's quotas alone.** By default `team quotas` deletes and rewrites the CEO's quotas as the leader's total. When another demo in the org shares the CEO, set `CEO_QUOTA` to false. Existing configs behave as before.

> Checked with `plan` on the Osmose config (local). Not yet run against an org.

---

## 2026-11-18 — Update Rev Intel: Revise draft's status sits under its button (v2.18.4)

### Fixed
- **"Revise draft" still looked idle.** Its status line was at the top of step 7, above the review panel, while the button sits below it, so on a long review the line was off-screen. It now shows right under the Revise draft button.

---

## 2026-11-18 — Update Rev Intel: Inspect and Draft show they're running (v2.18.3)

### Fixed
- **"Save & inspect org" looked like it did nothing.** Inspect ran, but its live output went to the log under step 8 (Build), far down the page, and the summary under step 2 only appeared when it finished 1–3 minutes later. Clicking again started another inspect: four ran at once in a live test. A status line under the button now shows "Inspecting the org…" while it runs, then ✓ finished or ✗ failed. "Draft with Claude", "Revise draft" and "Re-run plan" get the same line under step 7.
- **One step at a time.** A second step started while one is still running is refused with a message saying which step is running.
- **A request that never reached the server no longer fails silently.** It now shows "Couldn't start …" in the status line.

---

## 2026-11-18 — Terminal setup: External Client App with PKCE (v2.18.2)

Salesforce's Connected App & External Client App security notice ends Connected App
support in Summer '27 and requires PKCE and refresh-token rotation. AIO's automatic
setup and the Web UI wizard already create compliant Local External Client Apps; the
manual fallback in the terminal `setup.py` still said to create a Connected App and
uncheck PKCE.

### Fixed
- **`setup.py` manual Salesforce steps** now say "New External Client App" (Distribution State: Local), add the "Enable Authorization Code and Credentials Flow" step, and say to leave PKCE and Refresh Token Rotation checked, matching the Web UI wizard. The Consumer Secret prompt says it can be left blank when the app doesn't require one (the token exchange already leaves a blank secret out).

---

## 2026-11-17 — The model dropdown wasn't on a reachable page (v2.18.1)

Found right after shipping v2.18.0: the Setup page's "Form" mode holds a second, fuller
AI Configuration card, but the mode toggle that reaches it is hidden (`setup.html:12`,
"wizard only for now") — the model dropdown added in v2.18.0 only existed on that
unreachable card, so it never showed up for anyone using the real Setup page.

### Fixed
- **Model dropdown moved to the Wizard's Step 0 AI Configuration card** (`#setup-ai-section`), the one every user actually sees, below the Claude key form and visible whether or not Claude Code's credentials were auto-detected. `saveAiModel()` now takes the select/result element IDs so the same function drives both the reachable wizard card and the dormant Form-mode one.

---

## 2026-11-17 — Pick which Claude model AIO uses for its own calls (v2.18.0)

AIO's own Claude calls (Web UI chat, story generation, Rev Intel drafting) each used a
hardcoded model with no way to change it from the UI.

### Added
- **Model override in Setup → AI Configuration.** Each AIO feature still defaults to the model suited to it (Sonnet for the "Ask Claude" chat assistant, Haiku for story/metric generation, Opus for Rev Intel drafting) — a new dropdown lets you force everything onto one model instead (e.g. for cost control). "Recommended per task" (the default) leaves every feature on its own model. The choice is saved to `config.json` (`anthropic_model`) via a new `/api/chat/save-model` endpoint and read by `claude_model.py`, a shared resolver (parallel to `claude_credentials.py`, which resolves the key/auth) that all four call sites (`assistant.py`, `revintel/llm.py`, `web-ui/builder.py`, the credentials Test button) now use instead of their own hardcoded constants.
- `tests/test_claude_model.py` (11 tests): `python3 -m unittest tests.test_claude_model -v`.

### Fixed
- **`web-ui/builder.py`'s story generation never used the Bedrock gateway's model ID correctly** — it passed the plain model name (e.g. `claude-haiku-4-5-20251001`) into the gateway's `/model/{id}/invoke` URL instead of the `us.anthropic.*` ID the gateway expects (the pattern `assistant.py` and `revintel/llm.py` already used correctly). Fixed as part of routing all three call sites through `claude_model.gateway_id()`.

> All 173 unit tests pass.

---

## 2026-11-17 — A slow data load no longer fails the build check (v2.17.13)

Found in a live test. No change to pages or steps.

### Fixed
- **Post-build validation waits for the data to finish loading.** The build moves on after 5 minutes of loading so the dashboard can be built meanwhile, and a load can take 15 minutes or more. Validation then counted rows while the load was still running and marked a good build "SDM query returned 0 rows" and failed. The build now waits for the load (up to 20 more minutes, with progress in the log) before testing Concierge and checking the data, so Concierge's answers come from the full data too. If it is still loading after that, validation says so instead of reporting a failure. A load that fails late is reported as failed, and running the build again re-sends the data.

- **A dropped connection while checking the data load no longer fails the build.** One status check that lost its connection (`Connection reset by peer`) ended the whole build. It now counts as a failed check, not a failed load, and the build keeps checking.
- **Running a build again while its earlier data load is still going no longer fails with "409 Conflict".** Data Cloud allows one load at a time per object, and the build saved the load's ID only after waiting, so a build stopped mid-load (crash, closed laptop, server restart) didn't know about it. The ID is now saved as soon as the load is created. Running the build again waits for that load to finish, then loads this run's data. A load whose upload never finished is aborted. If Data Cloud still reports a conflict, the build waits for the open load once and retries. An open load AIO didn't start is never touched; the build stops with a message instead.

### Added
- `tests/test_ingest_wait.py` (14 tests) and `tests/test_ingest_resume.py` (10 tests): `python3 -m unittest tests.test_ingest_wait tests.test_ingest_resume -v`.

> Tested live 2026-11-17 on AIO Dev, Tableau Next, daily data (584,800 rows): a load running past 5 minutes logged "Data is still loading… waiting", then "✓ SDM query returned 584800 rows", 16/16. A build stopped mid-load (server killed) and run again logged "An earlier data load for this demo is still running — waiting for it to finish first", then loaded its own data with no 409: 584,800 rows, 16/16, Concierge 6/6, no loads left open. The dropped-connection retry is covered by tests only (it can't be forced live). All 162 tests pass.

---

## 2026-11-16 — Connections pin themselves to their own org (v2.17.12)

### Fixed
- **"Cross-org" failures on OAuth or MCP**: a connection whose login URL is the generic `login.salesforce.com` (or `test.salesforce.com`) signs in to whichever org the browser is logged into. Clicking MCP on one connection right after signing in to another org's connection sent the browser to the wrong org and failed cross-org, and the same mix-up once saved one org's login under another connection. After every successful login or token refresh, AIO now replaces a generic login URL with the org's own My Domain (`*.my.salesforce.com`, from the login response). Each connection then always signs in to its own org, whatever the browser is logged into. A connection that already has a My Domain is never changed, and existing logins keep working (a My Domain accepts the same tokens).
- **Existing connections repair themselves** the next time AIO refreshes their login (within about two hours of use) or the next time you click OAuth or MCP on them. Until then, make sure the browser is signed in to that connection's org before clicking OAuth or MCP.

### Added
- `connections.pin_login_url()` and `tests/test_login_url_pin.py` (9 tests, no org needed): `python3 -m unittest tests.test_login_url_pin -v`.

> Found 2026-11-16: MCP on Tableau Next & Slack (`login.salesforce.com`) failed cross-org right after authorizing AIO Dev (My Domain). All 138 unit tests pass.

---

## 2026-11-16 — MCP logins stay with their own connection (v2.17.11)

### Fixed
- **MCP login expiring after one build, or failing with "app_not_found"**: when an MCP login refreshed, `web-ui/mcp_client.py` saved the new token under the *active* connection instead of the one it came from. The other connection kept a token Salesforce had already retired (`invalid_grant` on its next build: SDM descriptions and Concierge skipped), and the active connection got another org's MCP token (`app_not_found: External client app is not installed`). It now saves the token under the connection that owns it (matched by MCP app ID and the token just used), under the config lock, and saves nothing when no connection matches. Same mistake as the v2.17.6 `get_sf_token` fix, in its second place.
- **If a connection's MCP check is red after updating**, click **MCP** on that connection once (Connections page) to sign in again.

### Added
- `tests/test_mcp_token_owner.py` (5 tests, no org needed): `python3 -m unittest tests.test_mcp_token_owner -v`. Three of them fail on the old code.

> Found in the v2.17.10 live test: AIO Dev's MCP failed on its next build after re-authorizing, and Tableau Next & Slack's MCP started returning `app_not_found`. All 129 unit tests pass.

---

## 2026-11-16 — Build logs no longer mix; Pulse delete removes the group (v2.17.10)

Found in the live test of v2.17.9. Both were already on `main`. No change to pages or steps.

### Fixed
- **Each build writes its own log.** With two builds running at once, both wrote to the log of whichever started last, so one build's log stopped after a couple of lines and the rest showed up in the other's. The Build Log on My Demos now holds that build's lines only.
- **Deleting a Pulse demo with "delete remote assets" also removes its group** (the "{Company} | {date}" group the build creates for subscriptions). It is deleted by the ID saved at build time, never by name.

### Changed
- **Dependencies have an upper limit.** `requirements.txt` kept its minimum versions and now also stops below the next major version of each package, so a breaking release can't arrive with a fresh install or an update. Nothing is reinstalled on existing installs. `requirements-known-good.txt` records the exact versions from a working install (Python 3.13, macOS, Apple silicon) for comparison if a package release ever breaks something.

### Added
- `tests/test_build_logs.py` (15 tests): `python3 -m unittest tests.test_build_logs -v`.

> Tested 2026-11-16 in a sandbox, not against a live site or org: 124 unit tests, including two builds logging at the same time and the group delete against a mocked site.

---

## 2026-11-16 — API calls can no longer hang forever (v2.17.9)

Nothing changes on screen, and builds take the same time.

### Changed
- **Every API call on the build path now has a timeout.** Most calls had none, so if Salesforce or Data Cloud ever stopped answering mid-request, the build would sit there until the server was restarted. Such a call now fails after 10 minutes with a normal error. The limit is long on purpose (it is Salesforce's own ceiling for one request), so no call that works today is cut short. Calls that already set a timeout keep theirs.
- **The home page no longer runs `git` on every page load** to show the build number; it reads it once at startup.

### Added
- `aio_http.py` (drop-in for `requests`, used by the 13 build-path modules) and `tests/test_aio_http.py` (9 tests).

### Looked at and left alone
- **Reusing connections between calls.** It would save a few seconds per build, but a reused connection that the server has closed can fail a request that would have worked on a fresh one.
- **The fixed waits in a Tableau Next build.** They add up to about 35 seconds (5s before the stream, 30s after it goes active), both documented as needed for Data Cloud to catch up. The build's time is the ingest job itself.
- **Row-by-row Hyper writing** (a second or two on a Pulse build) and **pinning dependency versions** (needs the package list from a known-good install).

> Tested 2026-11-16 in a sandbox, not against a live org: 109 unit tests, every converted module imported (also from outside the project folder), and a local server that stalls mid-request to confirm the call ends with the usual `Timeout` error.

---

## 2026-11-16 — Customer demo files removed from the repo (v2.17.8)

### Removed
- **Two built demos that carried customer names** (`demos/waste_connections_route_ops/`, `demos/gocarwash_membership/`) and a stale June snapshot of the code (`analytics_builder.zip`). None of them was used by AIO. The data in them was generated, and they held no credentials.
- After updating, the "waste_connections_route_ops" entry disappears from My Demos. It was a copy of someone else's build, not a demo in your org.

### Changed
- `.gitignore` now says why `demos/` is ignored and names the only files under it that are tracked: the dashboard templates (`demos/*_package.json`).
- Two integration notes used the removed demo as their example; they now say `{slug}`.

> The files are still in the repo's history. Removing them from history is a separate decision (it means every install has to be re-cloned).

---

## 2026-11-16 — Fixes from the live tests of v2.17.3 (v2.17.7)

Found while testing v2.17.3 against AIO Dev. All were already on `main`. No change to pages or steps.

### Fixed
- **The story's culprit now reaches the data.** The Build page dropped the story's `signal_plan` when it started a build, so the data picked a random culprit, skipped the signal check, and the walkthrough could name a different segment than the dashboard showed. The page now sends the generated story whole.
- **CRM Accounts no longer collide between demos.** Account external IDs were `E-0001`, `E-0002`, … in every build, so a second demo in the same org overwrote the first demo's Accounts. They are now `{demo}-E-0001`. The demo's data is unchanged (Entity ID is still `E-0001`). Demos built before this keep their existing Accounts.
- **Delete demo → "delete remote assets" cleans up the right org, completely.** It now uses the connection the demo was built with (not whichever is active), and also removes the data stream and its DLO and the demo's CRM Accounts. A demo with both Pulse and Tableau Next outputs has both cleaned up. Accounts from older builds are left in place and the result says so, because those IDs may be shared with another demo.
- **CSV written once.** With CSV output on, the file was written and logged twice per build.
- **The story can no longer name a segment that isn't in its data.** Claude sometimes wrote a story about, say, the "West" region while the Region values were states. The build then had no usable culprit. The story is now checked when it's generated: small mismatches are fixed, Claude is asked to correct the plan once, and if it's still wrong the Story step says so and asks you to generate again.
- **Rebuilding a demo with a changed story works.** A second build for the same company with different metrics or dimensions reused the first build's Data Cloud schema, so metrics were missing and the dashboard had no rows. A changed story now gets its own schema, and resuming a build whose story changed starts over instead of continuing on the old data. Deleting a demo still leaves the schema entry on the Ingest API connector (the API can't remove it); it does no harm.

### Not changed
- **Accounts aren't linked into the SDM** (no Account data object or relationship). CLAUDE.md described this step, but `/build-demo` had moved it out and Web UI builds never had it. CLAUDE.md now says so. Building it needs the org's Account stream to carry `Demo_External_ID__c`, which can't be added over the API.

### Added
- `tests/test_live_findings.py` (35 tests): `python3 -m unittest tests.test_live_findings -v`.
- `crm_upserter.demo_external_id()` and `crm_upserter.delete_records_by_id()`.

> Tested 2026-11-16, live on AIO Dev at `c601514` (CRM actionability off): a page build passed the signal check and the dashboard's worst segment matched the walkthrough; a rebuild with a different story got its own schema with all 6 metrics and rows; an unchanged rebuild reused that schema; delete with remote assets (twice) removed the dashboard, vizzes, SDM, workspace, stream and DLO and nothing else. Unit tests only (mocked): the plan-repair path (a bad plan sent back to Claude, and the Story-step error), because the live story's plan was valid first time, and the Account delete.
## 2026-11-16 — Each connection uses its own Salesforce login (v2.17.6)

### Fixed
- **Wrong org on a connection**: testing (or building against) a connection that wasn't the active one could use the *active* connection's login. The AIO Dev card showed the Tableau Next & Slack org's user, instance and Data Cloud. `get_sf_token(config)` didn't know which connection a config belonged to, so it read the active connection's cached token. When it did refresh, it saved the other connection's new tokens over the active one's. It now finds the connection from the config's own credentials, and saves nothing when none matches. Browser re-logins save under the right connection too. This affected the Connections page Test button and every Web UI build step that loads a connection's config, since token caching was added on 2026-10-20.
- **MCP login on an older MCP app**: `invalid client credentials` after the browser said "Authenticated" means the org's `AIO_MCP_Client` app requires a consumer secret, which AIO doesn't send. Redeploy it with `org_bootstrap.deploy_apps(alias, update_existing=True)`; it keeps the same consumer key. (Done for AIO Dev.)

### Added
- `tests/test_sf_token_profile.py` (6 tests, no org needed): `python3 -m unittest tests.test_sf_token_profile -v`.

> Tested 2026-11-16: the AIO Dev Test call that returned the Tableau Next & Slack org now reports its own expired login; Tableau Next & Slack still tests OK. All 65 unit tests pass.

---

## 2026-11-16 — Installer puts a working AIO Builder on the Desktop (v2.17.5)

### Fixed
- **Desktop AIO Builder from the installer**: `install_remote.sh` copied the app to the Desktop. The launcher finds its install from its own folder, so the copy looked in `~/Desktop`, reported "AIO is not installed", and never got launcher fixes or the icon. The installer now puts a link to the real app on the Desktop instead. Opening it runs the app inside the install folder. A copy left by an earlier install is moved to the Trash and replaced with the link; anything else with that name is left alone.

> The link behavior was tested on macOS 27.2.1 (opening a linked app runs the real bundle from its own folder). The installer step itself was checked by reading and `bash -n`, not by a fresh install.

---

## 2026-11-16 — AIO Builder launches on macOS 27, and has its own icon (v2.17.4)

### Fixed
- **AIO Builder on macOS 27**: double-clicking it failed with `bash: install_sf_cli.sh: Operation not permitted` and `arch: realpath failed on .venv/bin/python`, then rebuilt `.venv` and still didn't start. The app opened Terminal with an AppleScript `do script`, and macOS 27 holds that shell to the AIO Builder app's own privacy permissions (none), so every file in the install folder was refused, even with Terminal's Desktop access on. The app now opens its script with `open -a Terminal`, which runs under Terminal's permissions. No privacy settings to change.
- **Already on macOS 27 and it won't start?** The broken launcher can't update itself. Run it once from Terminal, from your AIO folder: `bash "AIO Builder.app/Contents/MacOS/launch"`. That pulls this fix; double-clicking works after that.

### Changed
- **AIO Builder icon**: the app has its own icon (blue tile, rising bars, "AIO") instead of the generic one, so it's easy to find in the AIO folder. `Info.plist` already pointed at `AppIcon`; `Contents/Resources/AppIcon.icns` was missing.

> Tested 2026-11-16 on macOS 27.2.1: opening the app the way Finder does failed before the change (no log entry, no server) and started the Web UI in 6 seconds after it.

---

## 2026-11-16 — Safety fixes under the hood (v2.17.3)

Nothing changes on screen: same pages, same steps, same buttons.

### Fixed
- **Deleting a demo**: demo folder names from the URL are now checked, so a crafted name (`..`) can no longer resolve to the project folder itself. The same check covers the other demo routes (open folder, build log, walkthrough, Close the Loop).
- **Update**: no longer runs `git stash` / `git stash pop`. `config.json` is gitignored, so the stash saved nothing and the pop applied whatever older stash was lying around.
- **Tableau Next ingest**: a failed CSV upload or a job that couldn't be closed now stops the build at that step with the API's message, instead of carrying on with no data. A slow ingest still continues as before, with a warning in the log. A failed CRM Account upsert is retried when the build is resumed.
- **Two builds for the same company**: clicking Build while that build is running joins it (and replays its progress) instead of starting a second build over the same folder. Progress now survives a page reload and a second tab.
- **config.json**: written atomically (a crash mid-write can't truncate it) and under a lock shared by the Web UI, build threads and the CLI tools, so a rotated Salesforce refresh token can't be overwritten by a stale copy. Signing in again no longer drops changes saved during the login.
- **Background tools** (Close the Loop, Sales Insights, Transfer Assets, Update Rev Intel) run with the server's own Python, so they always see the packages installed in `.venv`.

### Security
- The Web UI only answers requests addressed to `localhost` / `127.0.0.1`, and API calls must come from its own pages. Other websites open in the browser can no longer send it requests.
- The Werkzeug debugger is off unless `AIO_DEBUG=1`.
- `config.json` is readable only by you (mode 600); existing installs are tightened at startup.
- Company names, column names and file names are escaped on the Build page.

### Added
- `web-ui/progress.py` (replayable progress channel) and `tests/test_web_safety.py` (34 tests; no org or network needed): `python3 -m unittest tests.test_web_safety -v`.

> Tested 2026-11-16 in a sandbox, not against a live org: the unit tests, plus a running server checked page by page (all pages and static files 200; foreign Host, cross-site Origin and `..` refused). The ingest and CRM changes were not run against Data Cloud.

---

## 2026-11-16 — Home page: In the Works, Transfer Assets in the UI, Rev Intel prerequisites (v2.17.2)

### Changed
- **Home page, Tools & Skills**: the Transfer Assets card now opens its Web UI page (it was marked CLI only). The Validate Pulse card is gone; the `/validate-pulse` skill still works in Claude Code. Update Rev Intel Data is labelled **(Advanced)**.
- **Home page, In the Works**: a new section with placeholder cards for Data Apps for Tableau Next, Data Apps for Tableau Cloud and Deploy Service Intelligence. They don't link anywhere yet.
- **Update Rev Intel Data page**: a Prerequisites box at the top. The org needs Revenue Intelligence installed and running (Revenue Insights, Einstein Account Management and the Customer Insights app EAM reads from, with the recipes run at least once), Collaborative Forecasting with a role-based forecast type, and Enterprise Territory Management with a territory model. It points to Save & inspect org for the checks.

---

## 2026-11-13 — Restart that comes back, and doesn't stop builds (v2.17.1)

### Fixed
- **Restart button**: the server sometimes didn't come back after Restart (nothing running, nothing in the log). A detached helper (`web-ui/restart_helper.py`) now waits for the old server to exit and the port to free up, then starts a fresh one, writing every step and any startup error to `aio_launcher.log`. If the server isn't back after ~30 seconds, the page says so and points to the log instead of hanging.
- **Restart during a build**: Restart now lists what's running (a demo build, Sales Insights, Transfer Assets, Update Rev Intel) and asks first, because restarting stops it. Update downloads the code but waits to restart until the jobs finish. Background jobs run on named threads (`_start_job`).

> Tested 2026-11-13 with the launcher's setup (`arch -arm64` venv Python, output through `tee`): two restarts in a row came back; a running job returned `busy` instead of restarting.

---

## 2026-11-12 — Roadmap voting on the home page (v2.17.0)

### Added
- **Roadmap panel** on the Web UI home page, between Getting Started and What's New, styled to stand out (gold title and edge, shaded container). Each SE ranks a **top 3** in order: 1st = 3 points, 2nd = 2, 3rd = 1. A "Your top 3" strip reorders or removes picks, the leading item is tagged "Most wanted", and every item shows its points and voters. SEs can suggest ideas, which go live right away for everyone to pick (and take the suggester's next free pick). Voting is anonymous (one random ID per install).
- **Roadmap org**: `Roadmap_Item__c` (points and voters roll up) and `Roadmap_Vote__c` (one ranked pick per voter per item) in the Tableau Next & Slack org, behind a public Apex REST endpoint (`AIORoadmapApi`) on the AIO Roadmap Site. Caps per install per day: 3 suggestions, 100 pick changes. All of it is in `roadmap/metadata*`.
- `roadmap_votes.py`: the Web UI's client (`/api/roadmap`, `/picks`, `/suggest`) and `sync`, which pushes ROADMAP.md's Top Priorities to the org.
- **AIO Roadmap Votes dashboard** (Tableau Next): points by item, first choices by item, roadmap vs SE ideas, plus Points / First Choices / Voters metrics, from a CRM data stream. `roadmap/build_dashboard.py` builds the stream and the dashboard (`--rebuild-stream` after adding vote fields).

### Changed
- ROADMAP.md: new Top Priorities list (Sales Insights customizations, Service Insights deployment, Data Apps for Tableau Next and Tableau Cloud, Studio in the Web UI); CRM actionability + close-loop in the Web UI moved to Completed.

### Docs
- CLAUDE.md Known Pitfalls: creating CRM data streams for custom objects over REST (and that fields can't be added to one afterwards); public Apex REST through a Salesforce Site.

> Tested 2026-11-12: Apex tests pass (ranked picks, reorder, removal, caps), public GET, picks through the Web UI, dashboard widgets all `Ok`.

---

## 2026-11-12 — CRM Analytics MCP server in setup (v2.16.0)

### Added
- **CRM Analytics MCP (`crma-beta`)**: Salesforce Automatic Setup (Web UI, `setup.py`, `org_bootstrap.py mcp`) now activates the CRM Analytics MCP server alongside the Tableau Next ones and, when it's active, registers it in Claude Code. It's read-only: 10 tools to list and get datasets, dashboards, lenses and apps, read field schemas (XMD), and run SAQL. It uses AIO's existing MCP app and login.
- `org_bootstrap.crma_mcp_url()`: the server's URL is per org (`.../mcp/v1/d/{My Domain}/analytics/crma-beta`), unlike Tableau Next's.
- Orgs without CRM Analytics or the beta show `crma-beta (not in this org)` instead of a failure (`OPTIONAL_MCP_SERVERS`).

### Docs
- CLAUDE.md Known Pitfalls: the `crma-beta` query flow and its quirks (fields only from `get_xmd`, `load "<id>/<version>"`, suffixed apiNames, very large `get_dashboard`, Flex Credits).
- ROADMAP: CRM Analytics answers in the Web UI assistant.

> Tested 2026-11-11 on the Tab Next & Slack org: all 10 tools, SAQL Amount by StageName on the Revenue Insights Opportunity dataset.

---

## 2026-11-12 — Signal verifier: check that the data tells the story (v2.15.0)

### Added
- **`signal_verifier.py`:** reads the generated DataFrame back and checks the story landed — the named culprit is the worst segment, at least 3% worse and well above the noise (z >= 2.5), the other segments move less, the drill-down cell is at least 1.15x the rest of the culprit, the counter-trend metric improves. Warns (never fails) when no segment is flat, the runner-up is within 85% of the culprit, supporting metrics don't follow, the decline is implausibly deep, or the settings design a story inside the noise. Idea adapted from the SE Data App Kit's `verify.py`.
- **Noise is measured from the data:** the same recent-vs-baseline change is taken at every earlier point before the onset and pooled over segments, so drift, AR(1) persistence and seasonality count as noise. One cutoff then holds for any background: a 5% story passes at `variability` 0 and fails at 1.5. Month-to-month differences (the first version) understated the noise about 3x; with cutoffs scaled down for gentle settings, 4 of 20 stories with no signal at all passed. Now 0 of 20 (1 of 20 at magnitude 0.02, was 15). With too little history before the onset to measure noise (under ~18 months for a 3-month onset), the strength cutoff rises to 10% and a warning says so.
- **Mean per row for every metric:** a Sum metric at daily or weekly grain was read as a monthly sum, so the partial current month and 4- vs 5-week months looked like a crash (up_is_good failed every build, up_is_bad read as improving). All 20 now pass.
- **Plans the data can't meet aren't redrawn:** a culprit or drill-down value that isn't in the data, a culprit off the dimension the generator signals on, a drill-down on the culprit's own dimension, or a counter-trend metric that is missing or is the primary. The report's `fixable_by_redraw` is False and the message names the problem (it used to burn 4 draws, then name some other segment).
- `tests/test_signal_verifier.py`: 25 tests (good story passes; wrong segment, weak signal, uniform decline, flat drill-down, missing counter-trend each fail; no signal never passes; noise follows the background; Sum with a partial month; short history; plan problems; RNG state; weekly/daily dates).

### Changed
- **Web UI `generate_data` redraws a missed draw** (up to 4, best kept) against the story's `signal_plan`. About 1 in 8 draws used to leave a neighbouring segment looking worse than the named culprit, so the walkthrough named the wrong segment; 1 of 60 miss now (Meridian sweep, magnitude 0.4, variability 0, 1.0 and 1.5). The report is saved as `story_config["signal_check"]`.
- **`data_generator.generate_demo_data` verifies and redraws too** (up to 3 seeds). The culprit comes from a new `signal_plan=` argument, else from the multipliers: the compound table's dimension, or the largest multiplier anywhere (it used to be the first dimension listed). **A config whose seed-42 draw misses now returns seed 43 or 44 data** (`df.attrs["signal_seed"]`); the global `random` / `np.random` state is left as the returned draw left it. It warns instead of raising and keeps the report on `df.attrs["signal_report"]`. Pass `verify=False` to skip. The original body is now `_generate_once`.
- **`generate_demo_data` daily and weekly data run through today.** Weekly used a fixed 4 weeks per month and ended two months early; daily ended at the start of the current month.

---

## 2026-11-12 — Transfer Assets: dashboard health badges, readable service errors (v2.14.5)

### Added
- **Dashboard list health badges:** after the list loads, each dashboard gets ✓ healthy, ⚠ N of M widgets erroring (they already error in the source and transfer the same way), or ✕ semantic model deleted (can't be packaged, so its checkbox is disabled). One dashboard GET each, 8 in parallel: 45 dashboards in ~13s. `transfer_assets.dashboard_health()`, `POST /api/transfer/health`.

### Fixed
- A failed package or deploy printed the Package & Deploy service's whole server traceback. The engine now prints one `ERROR` line with the service's own message, and the page shows it in red under the button. `SDM_NOT_FOUND` explains itself: the dashboard's semantic model was deleted in the source org (the dashboard is broken there too), so pick another dashboard.

---

## 2026-11-11 — Installer works on Intel Macs and fresh Macs (v2.14.4)

### Fixed
- **Intel Macs:** the AIO Builder launcher ran Python through `arch -arm64`, which fails on Intel ("Bad CPU type"), so it rebuilt the venv on every launch and the server never started. It now uses `arch -arm64` only on Apple Silicon (`hw.optional.arm64`).
- **Python on fresh Macs:** macOS ships Python 3.9, and `AIO Installer.app` (launched from Finder with a minimal PATH) found only that one even when a newer Python was installed. Both installers now add `/opt/homebrew/bin` and `/usr/local/bin` to PATH, use the newest `python3.13`…`python3.10` they find, and link straight to the python.org macOS installer when there's none. The launcher's venv rebuild uses the same lookup.
- **git:** both installers check for Apple's Command Line Tools before cloning and open Apple's installer if they're missing, instead of failing partway.
- `.mcp.json` (personal MCP config that can hold tokens) is now gitignored.

### Docs
- README Prerequisites and QUICK_START list a Mac (Apple Silicon or Intel), Python 3.10+ (macOS has 3.9), git / Command Line Tools, and Claude Code or saved Claude credentials.

---

## 2026-11-11 — Salesforce CLI installs without Homebrew (v2.14.3)

### Fixed
- With no Homebrew, `install_sf_cli.sh` only printed instructions, and the suggested Homebrew command breaks when shared through Slack (it turns the quotes curly). It now downloads the official Salesforce CLI installer (`sf-arm64.pkg` / `sf-x64.pkg`, signed and notarized) and opens it in the macOS Installer, which asks for the Mac password itself. It opens once (`.sf_pkg_offered`); later launches print the link.
- The setup error and Setup page hint point to that installer when Homebrew is missing, and the error no longer says "use manual setup below" twice.

### Docs
- README / QUICK_START: Homebrew is optional; the Salesforce CLI installer is listed for Macs without it.

---

## 2026-11-11 — Installer adds the Salesforce CLI; Homebrew in the prerequisites (v2.14.2)

### Fixed
- New SEs without the Salesforce CLI hit "Salesforce CLI not found" on Salesforce Automatic Setup, because no installer set it up. New **`install_sf_cli.sh`** installs `sf` with Homebrew (or npm) when it's missing and otherwise prints how to install it, including the Homebrew command when Homebrew is missing too. It always exits 0, so an install or launch never stops on it. It runs from `install_remote.sh`, `AIO Installer.app`, `install.py`, and the **AIO Builder launcher**, so existing installs pick it up on their next launch.
- The setup error (`org_bootstrap.preflight`) and the Setup page hint now say to install Homebrew first when it's missing, and to relaunch AIO Builder after installing the CLI.

### Docs
- README **Prerequisites** and QUICK_START gain a "Before you start" checklist: Python 3.10+, Homebrew, Salesforce CLI.

---

## 2026-11-11 — Transfer Assets: login check, Reconnect, step badges (v2.14.1)

### Fixed
- A transfer from the Web UI crashed when an org's Salesforce login had expired: the background job tried to open a browser login and failed with `Address already in use` on the OAuth callback port. Background jobs now set `AIO_NO_BROWSER_REAUTH`, so `connections.get_sf_token` raises `ReauthRequired` instead (`allow_browser=False` does the same in-process). The transfer prints one `AUTH_ERROR` line and the page offers Reconnect.

### Added
- **Transfer Assets page:** picking an org checks its login right away (✓ Signed in, or ⚠ expired with a **Reconnect** button that runs the same OAuth login as Connections). Check transfer and Transfer show step badges (Package → Source data → Target data; Package → Data → Deploy n/N → Verify) with the current step's detail, so the 30-second stream listings and the row copy don't look hung.

---

## 2026-11-10 — Transfer Assets: tested engine + Web UI page (v2.14.0)

> Tested end to end on 2026-11-10: AIO Test Org → AIO Dev, 5 dashboards (Z, F, dynamic composed, Exec Summary, Trend & Breakdown) into one workspace and one SDM, 18,000 rows copied, every widget `Ok`, all 6 metrics returning the source's values, layouts identical to the source.

### Added
- **`transfer_assets.py`**, the engine behind `/transfer-assets`: `list`, `plan` (read-only), `run`, `verify` and `remove`. `run` packages the dashboards, creates the target's data stream and copies the rows when it's missing, deploys the first dashboard with a new workspace + SDM and the rest into it, then checks every metric against the source. Checkpointed and resumable; `remove` deletes only what the transfer created.
- **Web UI → Skills → Transfer Assets:** pick source and target orgs and the dashboards, Check transfer (read-only), Transfer, Remove.

### Fixed (the skill's inline code)
- Target data was matched by DLO prefix, which embeds the connector name, so it never matched across orgs with different connectors. Now matched by schema name.
- The schema fields were read from a stream GET key that doesn't exist (`dataLakeFieldInputRepresentations`), and the Query API columns from `metadata.columns` (the metadata is a dict keyed by column). Both came back empty.
- Multi-dashboard transfers created a workspace + SDM per dashboard, because the deploy status doesn't name the SDM.
- `/ssot/data-streams?limit=500` returns 400. It now pages at 200.

---

## 2026-11-10 — Trend & Breakdown: no empty band above the last chart (v2.13.1)

### Fixed
- Trend & Breakdown had a 15-row empty band before its full-width breakdown (the captured layout's hole where the source had a widget). Role-based templates now close any vertical gap larger than 2 rows.

---

## 2026-11-10 — Revenue Intelligence demos keep moving: `roll` and `add` (v2.13.0)

> Previews for Nov 10, 17 and 30 and Feb 20 behave as designed. Applied live on the Tab Next & Slack org on 2026-11-10: `roll` updated 23 opportunities and 12 line items and logged 65 activities; `add` created 8 deals with line items; the org then showed 51 new OpportunityHistory rows. Backups are in the demo's `out/`.

### Added
- **`python3 -m revintel demos/{slug} roll [--apply] [--refresh]`** — a built Revenue Intelligence demo otherwise stands still: nothing closes after the load date, and Revenue Insights' "last 7 days" tiles, Closed Won line and Changes tabs go flat (a fresh load shows one huge jump, then nothing). Only *edits* create the OpportunityHistory those read, and a reset + reload can't back-date, so `roll` plays the days since the last roll through the open deals:
  - deals reach their close date and close (won / lost) or slip; a slipped commit drops back to best case
  - stages advance as close nears; healthy renewals turn At Risk and counter-trend ones recover
  - amounts (via the line items) and close dates drift
  - culprit segments slip, lose the churn product (with loss reasons) and drift down more; counter-trend segments less
  - activity is logged against the opportunities, leaving at-risk and quiet culprit deals bare, so RI's "No Activity" list shows the deals worth coaching on
- Dry run by default: prints counts, per-segment results and the effect on this month's Closed Won and Commit, and writes `out/roll_plan.json`. `--apply` backs up the before-values first and refuses future dates; a second run on the same day needs `--force`. Only touches opportunities with the demo's external-ID prefix.
- **`python3 -m revintel demos/{slug} add [--apply] [--count N]`** — `roll` moves the deals that exist; `add` creates new ones, so the New tab and pipeline coverage change week to week. Each new deal is an expansion on a pool account for a product it doesn't own (the whitespace EAM shows), stage mix 65% Targeting / 25% Needs Analysis / 10% Proposal, sized from the account's headcount like the original load, with a first logged activity on about half. Counter-trend segments generate more than culprit ones; a segment's `boost` weights its favourite products. About 8 a week by default (`ADD = {...}` tunes it). Same safety as `roll`: dry run by default, once a day unless `--force`, no future dates, created IDs saved to `out/add_<date>.json`.
- **Update Rev Intel page:** "Keep the data moving" — Preview roll / Roll forward, Preview add / Add deals, and one button that rolls, adds and refreshes CRM Analytics. Writing needs a confirm click.
- `ROLL = {...}` in the config tunes the rates (see `roll.DEFAULTS`).
- **`roll --close today=3,2026-11-04=1`** closes deals on chosen dates (back-dating works) so a flat month gets a Closed Won staircase on demand. Picks Commit / Best Case deals weighted by Commit, Einstein score, segment health and smaller size; `--keep "name,name"` freezes story deals, `--max-deal` sets the size cap, `--close-only` skips the day simulation. Deals with a higher Einstein score are also less likely to slip in the normal roll.

### Docs
- `/update-rev-intel` pre-approves `roll`, `add` and `refresh` (any demo folder) in its `allowed-tools` header, so SEs aren't blocked by auto mode's write check on a shared org and need no settings of their own. `reset`, `apply` and `team` are not pre-approved.
- `/update-rev-intel`: `roll` and `add` are the default way to keep dates fresh; `--dates` (reset + re-anchor) is for re-dating the story itself.
- CLAUDE.md: `roll.py` in the project structure; new Revenue Intelligence pitfall (no week-over-week movement after a load; Amount is read-only with products; RI "No Activity" reads opportunity activity).

---

## 2026-11-10 — Every dashboard template works on any demo (v2.12.0)

> Tested on a 6-metric, 4-dimension Tableau Next demo in a fresh test org: each template built through the Web UI's own `run_build`, then every dashboard read back (all widgets `Ok`), every viz queried for data, and the stored assets scanned for leftover customer text. Z Layout's payloads are byte-identical to before.

### Fixed
- **Executive Summary and Pharma Analytics never deployed.** They were captured from customer demos, so their vizzes pointed at fields no other demo has; the build silently fell back to a generic dashboard and reported success. They're now remapped by role: dates, measures and dimensions map to the demo's own; static KPI numbers become real metric tiles; titles come from the demo's metrics ("Net Revenue Retention by Month, Year over Year"). Both open with a large, left-aligned dashboard title where the customer's logo was.
- **Pharma Analytics is now Trend & Breakdown** (4 KPIs, year-over-year trend, three breakdowns). The template packages and picker previews no longer contain the source customers' names, data, logos or semantic model.
- **F Layout skipped its story styling:** its vizzes are named `Donut_Chart1`, `Details_Table1`…, so the rules that add metric columns to the details table and turn a donut on an average metric into a bar didn't apply. They now match by role.
- **A template that fails says so.** The build warns in the log and the final message, and the walkthrough opens with a note naming the template and the reason. The fallback dashboard is still built so the demo isn't empty.

### Removed
- **Multi-Page KPI template** (captured from one customer's demo; too large for a demo build).

---

## 2026-11-10 — README: correct Web UI port

### Fixed
- The README and the installer's header comment said the Web UI opens at `localhost:5050`; it's `localhost:5100` (what the installer and launcher actually use).

---

## 2026-11-10 — No false "update available" for unpushed work (v2.11.1)

### Fixed
- The Web UI offered an "update" whenever the local `VERSION` differed from GitHub's, so a copy with unpushed commits was told to update to GitHub's *older* version (e.g. "you have 2.11, update available: 2.10"). It now offers an update only when GitHub has commits this copy doesn't. Tested ahead / behind / same against a stand-in GitHub. (Clicking Update in that state was already harmless: the updater skips copies that are only ahead.)

---

## 2026-11-10 — The Web UI assistant can read AIO's docs and your demo logs (v2.11.0)

> Tested end to end through `/api/chat` with real Claude calls on the Salesforce gateway: a "Cyclic relationship detected" question was answered from CLAUDE.md Known Pitfalls and the deploy log, with file:line citations, in about 9 seconds; a deploy-status question was answered from the checkpoint and logs. Path escapes, `config.json` and credential files are refused; secret-looking JSON values are redacted.

### Changed
- **"Ask Claude" troubleshoots instead of guessing.** It now runs on Claude Sonnet 5.5 (was Haiku 4.5, 1,024-token answers) with read-only tools: search and read AIO's docs (CLAUDE.md Known Pitfalls, guides, every skill's instructions), list demos and read their checkpoints and logs, see recent Build Demo / Update Rev Intel / Deploy Sales Insights job logs from the server, and list connections. It shows what it's doing ("Searching the docs for…", "Reading demos/…") and cites file:line. It can't change anything: it tells you what to click or which command to run.
- Its skills list and page hints are current: all ten skills are read from `.claude/commands/`, and Update Rev Intel and Deploy Sales Insights pages have hints.
- `web-ui/assistant.py` holds the tools and the tool loop. The Build Demo story generator and the credentials Test button keep their model.

### Fixed
- Sales Insights verify printed the last year's metric value (next year, usually 0). It now prints this year's.

---

## 2026-11-10 — v2.10.0

Release marker for everything since v2.9.0 (entries below, back to 2026-10-30). Highlights:
- **New skills:** `/update-rev-intel` (tailor a demo org's Revenue Intelligence data, with Research customer and Upload documents in the Web UI) and `/deploy-sales-insights` (standalone Sales Insights on any Data Cloud org, now with its own Web UI page)
- **Setup:** zero-click Salesforce org setup that also activates the Tableau Next MCP servers; Claude credentials detected from Claude Code automatically
- **Tableau Next builds:** dashboards and data follow the story out of the box (story-driven composer, realistic segment differences and seasonality), Dynamic Dashboard template, Concierge retry
- **CRM Analytics:** rebuilds update dashboards in place; SE playbook captured
- **Updates:** install new dependencies, restart the server, and never delete unpushed commits

---

## 2026-11-10 — Updates never delete unpushed commits

> Tested in throwaway clones (ahead / behind / diverged from a stand-in GitHub) for both the launcher and the Web UI Update button.

### Fixed
- **Auto-update deleted local commits.** The AIO Builder launcher and the Web UI Update button ran `git reset --hard origin/main` whenever local `HEAD` differed from GitHub, including when the local copy was only *ahead*. On launch that wiped two committed-but-unpushed commits (recovered from the reflog). Now:
  - **only ahead** (nothing new upstream): no reset; "Already up to date. This copy also has commits that aren't on GitHub yet."
  - **diverged**: the local commits are saved to a `backup/pre-update-<timestamp>` branch first, then the reset runs as before
  - **behind** (the normal case): unchanged
  
  `/update` follows the same rule.
- **The sidebar restart button didn't restart anything.** `/api/restart` touched a file to trigger Flask's auto-reloader, but the server runs with the reloader off. It now re-executes the server in place, the same way the Update button does (shared `_schedule_restart()`), so code changes on disk load. Tested on a second instance: same port, back up within seconds.

---

## 2026-11-09 — Deploy Sales Insights in the Web UI

> Tested with the Flask test client and on a second server instance (port 5199): page renders, profiles list with org URLs and deploy state, unconfirmed writes rejected, `check` and a no-op `deploy` on aio-dev run through the job/poll endpoints, deployed state renders (headless Chrome). A full fresh deploy hasn't been run from the page yet.

### Added
- **Deploy Sales Insights page** (replaces the info-only placeholder): pick a Salesforce connection (listed with its org URL and whether Sales Insights is deployed there), **Check org**, **Deploy** with a 7-phase tracker and live log, the finish-in-Tableau-Next items (share the workspace; business preferences fallback) and the demo story, and **Remove** (deletes only what the deploy created). `?profile=<key>` preselects a connection.
- `/api/sales-insights/profiles | run | job/<id>`: one job per connection. Writes need confirmation. Progress is polled, so a page reload during a 10–15 minute deploy reconnects to the running job. Logs also go to `demos/sales_insights/{profile}/{action}.log`.
- `python3 -m salesinsights check --profile <key>`: read-only preflight (login, ingest connector, source-org guard, earlier deploy).

---

## 2026-11-09 — Dynamic Dashboard tile; Skills section in the sidebar

> The build path ran on demo_build_test_1 with Z Layout + Dynamic selected: both dashboards were created, 16/16 checks passed, and the org was left with exactly those 2 dashboards and 10 vizzes. All Web UI pages render with the new sidebar (Flask test client).

### Added
- **Dynamic Dashboard tile** in the Tableau Next template picker. It runs the story-driven composer (`compose_dashboard_runner`) inside the build, after a layout template or on its own. The window and direction come from the story. A rebuild replaces only the composed assets it tracked. `compose_dashboard_runner.main()` now takes an argument list for in-process calls.
- **Skills** section in the sidebar with Update Rev Intel (moved from Manage) and Deploy Sales Insights.
- `/deploy-sales-insights` page: what the skill deploys, the demo story, and the commands to run it. **Sales Insights is still CLI-only.** The page explains how to run it from Claude Code or a terminal. The home page card links to it.

### Fixed
- The template picker says "Select one or more", but the build only used the first checked template. It now receives every checked tile (`dashboard_templates`), so Dynamic can be combined with a layout. Picking several layout templates still builds only the first.

---

## 2026-11-09 — Story-driven dashboard composer follows the signal plan

> Ran `compose_dashboard_runner.py` on demo_build_test_1: 5 vizzes plus a dashboard, all 16 widgets `Ok`. Each chart's claim was checked against the data, which found the two title and level problems fixed below. The level fix was checked across 12 generated builds (story's region and segment lowest in 12 of 12). The demo's own data predates it.

### Changed
- **Composer reads `signal_plan`.** The culprit sets the "where" dimension and segment, the drill-down sets the "why" dimension, and the counter-trend metric gets a full-width dual-axis row ("Win Rate fell while In-Person Activities rose"). The runner uses the full saved story and a short dashboard title (it used the whole story paragraph).
- **"Why" breakdown of an average is a heatmap**, not a stacked bar. Stacked win rates add up to nonsense totals (~85%). Sum metrics keep the stacked bar.

### Fixed
- The "where" chart said "{segment} drove last month's decline", but it shows levels (`show_change` was never implemented). That was false whenever another segment fell more that month. It now says "{segment} has the lowest {metric}".
- **The story's segments weren't always the lowest.** Segment-level variety could start the named culprit or drill-down above average, so after the decline another segment was still lower (Mid-Market 15.7% vs the declining Enterprise 17.3%). Those segments now start at the average level (`Realism(neutral=…)`). The drill-down cell is also included in the signal scaling, so the 45% cap no longer flattens it back to the rest of the culprit.

- **Dashboards with the fit-to-width table failed to create** (500 "Can't display visualization because it uses features…"). The builder then fell back to a plain dashboard. A dashboard holding a Table-layout viz is now posted on v67.0 too. The post-build check, which read that table on v66.0 (422), retries on v67.0.

---

## 2026-11-09 — The data follows the story; readable trend axis; metrics in the details table

> Rebuilt demo_build_test_1 on its org through `run_build` (16/16 checks passed). Concierge now walks the story's own path: win rate 30.5% → 26.2% over 6 months → West worst → Enterprise worst within West (31.6% → 26.1%) → West deal size down ~45% → in-person activities up (~4,550 → 5,564 a month). The vizzes read back from the org with the new settings. The dashboard hasn't had a visual check in the browser yet.

### Fixed
- **The walkthrough and the data named different culprits.** The generator picked the culprit segment at random, so a story about "West / Enterprise" built data where Midwest was worst. The story now returns a structured `signal_plan` (culprit, drill-down value, counter-trend metric, onset), and the generator follows it. `apply_signal_plan()` puts the culprit's dimension first and the drill-down dimension second. In 9 of 10 test builds, the story's segment came out worst.
- **The counter-trend metric declined with everything else.** The plan's `counter_trend_metric` now rises (In-Person Activities +36% by the latest month), and the Concierge counter-trend question asks about it.
- **The signal onset ignored the story.** It was always 3 months, even when the story said 6–8. It now comes from `onset_months_ago`, and the comparison window follows it.
- **Trend line x-axis labels were cut off ("12/...").** The date had no grouping, so each day was its own header. It's now month-level (`Mdy`, the function the product's own line charts use).
- **The details table showed dimensions only.** It now has the first three metrics as columns (`table_measures`). It's now fit to width: it's created in the product's Table layout (`_to_table_layout()`, posted on v67.0), because the template's layout can't fit to width.
- The full story is saved to the checkpoint (`story_config`), so rebuilds and Retry Concierge keep the company overview and the signal plan.

---

## 2026-11-09 — Demo data looks real: segment differences, seasonality, movement

> Compared on demo_build_test_1's story across 20 random builds: before the signal, win rate now moves about 1 point a month (was 0.2) and regions differ by 2–5 points (was 0.3). Deal size runs Enterprise ≈ $245K > Mid-Market ≈ $183K > SMB ≈ $120K (was ≈ $185K for all three). 18 of 20 builds have a culprit region at least 1.5 points worse than the next. Not yet built into an org.

### Changed
- **New `data_generator.Realism`**, used by both the Web UI and `/build-demo` generators. It adds segment levels, yearly seasonality, per-segment drift and monthly shocks that survive averaging, and noise relative to the value. All of it is applied before the designed signal, so the story is unchanged. `variability` sets the strength (0 turns it off).
- **Signal scaled, not clipped.** The worst segment now drops at most 45% (`signal_scale()`, was up to 100%: 30% → 10%), and every segment keeps its designed ratio.
- The culprit's drill-down cells are centered on the culprit's own multiplier. An independent 1.2–2.8× draw could leave the culprit level with the moderate segment.

### Fixed
- Noise was a fixed ±0.02, so it was invisible on money metrics ($185K) and cancelled out once averaged. It's now relative to the value.
- Sum metrics were multiplied by 1,000 even with a real `base_range` (In-Person Activities 32–48 became ≈ 40,000). The ×1,000 now applies only to legacy 0–1 ranges.

---

## 2026-11-09 — Retry Concierge for a built demo

> Ran against demo_build_test_1, where Concierge still returns 404: the clear error and the cleaned-up walkthrough section both work. The capture path was checked with a mocked Concierge (6 of 6 answers written into the walkthrough).

### Added
- **Retry Concierge** button on My Demos (Tableau Next demos) and `python3 web-ui/builder.py concierge <slug>`. These ask the story's questions again and replace only the walkthrough's Concierge section. Use it when Concierge wasn't available at build time.

### Fixed
- When Concierge returned an error, every prompt failed with `'list' object has no attribute 'get'`, and the error text went into the walkthrough as the "Expected response". Errors now show Salesforce's own message (e.g. "Concierge isn't available on this org yet (404)"). Capture stops after the first failure, and the walkthrough lists unanswered questions as "not captured".
- A failed capture blocked any retry, because the step only ran when no results were saved. It now re-runs until at least one answer is captured.
- **Concierge reported a 30%→23% win-rate drop as "stable".** The business preferences told it to compare the last 6 months with the prior 6, while the signal starts 3 months back. The window now comes from the signal onset (`trend_window_months()`), and the Concierge questions name it ("over the last 3 months").
- Follow-up questions said "that region", and Concierge asked back which one. They now name the segment the drill-down answer found ("the Midwest region"). The counter-trend question asks which segment is improving, instead of asking whether the lead metric "is also declining".
- Walkthrough answers render `$` and Concierge's markdown (bold, headings, bullets) properly.

---

## 2026-11-06 — CRMA: rebuilds update in place, SE playbook captured

> Checked with mocked API calls (update, deleted-dashboard and first-build paths). Not yet run against a CRMA org.

### Added
- **`CRMA_BUILD_PLAYBOOK.md`**: an SE-contributed playbook from the ATI Restoration build. It covers the crash list, widget cookbook, faceting, lenses, LWCs in dashboards, record actions and branding. Its API rules are summarized in CLAUDE.md Known Pitfalls. A "Polished CRMA mode" item based on it is in ROADMAP.md.
- `crma_dashboard_builder.upsert_dashboard()`: PATCHes the demo's saved dashboard in place (checkpoint `crma_dashboard_id`), or creates one if there's none.

### Fixed
- **CRMA rebuilds no longer pile up copies.** The Web UI POSTed a new dashboard on every run, and each copy got an auto-suffixed developer name. It now updates the saved one in place. `/build-demo`'s Smart Template path reuses the app it made earlier (`existing_app_id`) instead of creating a new app each run.
- `CHART_TYPE_MAP` no longer maps to CRMA chart types that break: `time` (white-screens the dashboard) is now `line`, and `donut` (renders as a bar) is now `pie` + `DONUT_PARAMS`.

---

## 2026-11-06 — Tableau Next dashboards tell the story out of the box

> From field feedback on a Corporate Relations demo (Adam D'Ambrosio). Checked offline against the Z Layout template and with a simulated metrics table. Not yet run against an org.

### Fixed
- **Flat trend lines.** The dashboard template's slots were filled with dimensions in SDM order, so the trend line could be colored by a dimension with no signal (e.g. Academic Program instead of Employer Partner). Slots now follow the story's dimension order, so the culprit dimension colors the trend line. This applies to the template, MCP and legacy REST paths.
- **The Web UI's metrics table was dropping the story's metric details.** Every Web UI build rebuilt the metrics from the table and lost each metric's description, why-it-matters, nouns, `base_range` and primary flag. Metrics with `up_is_bad` sentiment were saved as `up_is_good`. The table now keeps the story's metric and applies only the edits.
- **"3000%".** Any metric with Average aggregation was formatted as a percentage, so an average of Days Until Renewal read 3000%. New `viz_templates.metric_unit()` / `is_percent_metric()` use the metric's `unit` (or the Web UI's Format column) and otherwise infer it from `base_range` and the label. They're used for the SDM calc fields, Pulse workbooks, MCP vizzes and CRMA. The data generator no longer caps non-percent averages at 1.0.
- **Donut of an average.** The donut slot becomes a horizontal bar unless its metric is a Sum.
- **Template styling.** The trend line's Y axis no longer starts at zero. Bars are colored by their dimension. Rate measures show as percentages. Unfilled placeholder text ("Section Subheader") is blanked.
- Captured Concierge answers that contain a percentage over 100% are flagged in the build log and the walkthrough.

### Added
- `template_deployer.remove_widget()`: removes a widget from both the `widgets` dict and the layout positions.
- `python connections.py token [profile]` prints AIO's own Salesforce token (`sf org display` hides the CLI's).
- `unit` field in `METRIC_CONFIG` (`percent` / `days` / `currency` / `number`), included in the story prompt and `/build-demo`.

---

## 2026-11-06 — Automatic setup activates the Tableau Next MCP servers

> Verified on a fresh org where both servers were inactive and had no `McpServerAccess` records yet: AIO created them and the MCP Servers page then showed both Active. On AIO Dev, where they were already active, nothing changed.

### Added
- **MCP server activation** — the automatic Salesforce setup (`/setup`, `setup.py`, Web UI) now activates "Tableau Next Beta" (`tableau-next-pilot`) and "Tableau Next" (`tableau-next`). That's the same as clicking Activate in Setup → Integrations → API Catalog → MCP Servers: it sets `McpServerAccess.Active` through the Tooling API. `python3 org_bootstrap.py mcp` does it on its own.
- If `tableau-next-pilot` can't be activated, setup says the `TableauPilotMCPServerEnabled` org permission is the likely cause and where to request it. That permission is still a manual request.

- **Setup progress bar** — the Web UI's automatic Salesforce setup now shows a progress bar, "Step 4 of 6 — Wait for the apps to go live · 1:12" with a spinner and running timer, a line saying what to do right now (e.g. "A Salesforce tab opened: click Allow"), and every step listed from the start with ✓ / ✗ and details. Checked with screenshots of the running, finished and failed states (fake responses, no org).

### Fixed
- The automatic setup's "waiting for the apps to go live" step could hang forever if the computer slept mid-wait: its checks had no timeout. Each check now gives up after 10 seconds and is retried.

---

## 2026-11-05 — Deploy Sales Insights: standalone deploy to any Data Cloud org

> Deployed end to end to a test org (aio-dev): 15 data streams, 171 semantic objects, 68 vizzes and 6 dashboards; all 471 widgets and 128 dynamic tokens read back `Ok`, and all 7 metrics return data. The dashboards haven't had a visual pass in the browser yet.

### Added
- **`salesinsights/` package** (`python3 -m salesinsights capture | generate | deploy | status | reset`):
  - `capture.py` (maintainer): turns the six Package & Deploy exports into one portable package. It keeps only the part of the SDM the dashboards use (15 tables, 78 fields, 136 calcs, 9 parameters, 7 metrics, 17 joins), adds bridge tables automatically, orders calcs by dependency, and switches data objects from DMOs to placeholder DLOs. Documented calc fixes in `SOURCE_FIXES`: one case-sensitive flag comparison, plus three reversed `DATEDIFF`s that made Average Days to Close and converted-lead Lead Age negative on realistic data.
  - `generate.py`: seeded synthetic data dated relative to today. Deals are simulated stage by stage, so history, weekly trend, pushes, stalls and activity all agree. The baseline story: one team behind, pushes clustered on two reps, a wide lead-conversion spread, and open deals with no activity. It validates the data against the contract before writing.
  - `deploy.py`: a checkpointed deploy that resumes after a failure. It refuses the source org, and `reset` deletes only what the checkpoint lists.
  - `package/`: the committed package (1.4 MB) and data contract, so every SE gets the same deploy.
- **`/deploy-sales-insights` rewritten** as a short wrapper around the CLI (was a 744-line description of a pipeline that never ran).

### Fixed (docs)
- New Known Pitfalls: copying DMO-based data objects onto DLOs (drop `standardDataObjectName`, keep `tableType: "Shared"` or multi-fact joins fail as cyclic), and case-sensitive string comparison in calcs.

---

## 2026-11-05 — Claude credentials detected automatically

> Tested with the Claude Code environment variables removed (as when the Web UI starts from the launcher): credentials found in `~/.claude/settings.json`, gateway test call and a chat message succeed, revintel resolves the same credentials, precedence cases pass, Setup and Connections pages render. Not clicked through in a browser yet.

### Added
- **`claude_credentials.py`** — one place for AIO's Claude credentials, used by the chat, Web UI story generation and Rev Intel drafting. It reads the Salesforce rollout's gateway URL, token and CA bundle from Claude Code's settings, so users no longer copy `echo $ANTHROPIC_AUTH_TOKEN` into the Web UI, and AIO follows the token if the rollout changes it. A key the user saves explicitly still wins; "Use Claude Code credentials instead" switches back.
- **Setup and Connections: Claude status** — "✓ Claude connected — using your Claude Code settings (Salesforce gateway)", a **Test** button (one tiny request), and "Use a different key". The paste form only shows when nothing is found.
- `/api/chat/test`, `/api/chat/use-claude-code`; `/api/chat/status` now says where the credentials come from (no secrets).

### Fixed
- A pasted gateway token now uses Claude Code's corporate CA bundle when it has none of its own.
- Chat's "No API key found" error now points to Setup → AI Configuration.

---

## 2026-11-05 — Deploy Sales Insights: design + verified API findings

### Added
- **`salesinsights/DESIGN.md`**: the design for rebuilding `/deploy-sales-insights`. It deploys the 6 original Sales Insights dashboards from the Tableau Next & Slack org to any org with Data Cloud, on seeded synthetic data. The design covers a capture → portable package step, a data generator and a checkpointed deploy. All 6 design spikes passed on a test org. No deploy code yet.

### Fixed (docs)
- **The relationship pitfall was wrong.** Ingest API DLO relationships don't drop their join criteria. The payload we documented does: top-level `leftFieldApiName`/`rightFieldApiName` are silently ignored (201 with `criteria: []`). Posted as `criteria: [{leftSemanticFieldApiName, rightSemanticFieldApiName, ...}]`, the joins work and query correctly. Corrected in CLAUDE.md, ENGINEERING_GUIDELINES §11, `/build-demo` and MCP_BUILD_GUIDE. `/build-demo` still denormalizes into one fact table by default.
- New verified Known Pitfalls in CLAUDE.md:
  - Custom-SQL logical views need API v66.0; v65.0 silently creates an empty view.
  - Read-only "setterless" keys (e.g. `dataDefinedGoals`) must be omitted from payloads.
  - REST dashboard POST at v67.0 `minorVersion=14` takes every widget type inline, but accepts tiles for metrics that don't exist.
  - Explicit DO and field apiNames are kept on SDM create.
  - Ingest schemas accept `DateTime` and `Boolean`.
  - `POST /services/data/v65.0/semantic-engine/gateway` queries an SDM over REST.

---

## 2026-11-05 — Updates install new dependencies

### Fixed
- **New Python packages now arrive with updates, not only on a fresh install.** Before, only the launcher installed dependencies, and only when `requirements.txt` changed during its own update. Updates made with the web UI's Update button or `/update` never installed anything. For example, `pypdf` was missing from existing installs.
  - New `deps.py` compares `requirements.txt` with what's installed and runs pip only for missing or outdated packages (about 0.1 s when nothing is missing).
  - **Update button:** installs the incoming version's new dependencies *before* switching code. If pip fails, the update isn't applied, so code and packages stay in step.
  - **AIO Builder launcher:** checks dependencies on every start. Only lines after its `git reset` changed, so an older launcher updating itself carries on cleanly.
  - **`/update`:** new step 3b runs `deps.py`.
- **The Update button now actually restarts the server.** The web UI runs without Flask's reloader, so after an update the old code kept running until the next relaunch. The button now re-executes the server once the update is applied, closing inherited sockets so the port is free.
- `pypdf` is in the root `requirements.txt`, the one installs and updates read.

---

## 2026-11-05 — Update Rev Intel: Upload documents

### Added
- **Upload documents** button on the Update Rev Intel page, next to Research customer. It takes the BRD, RFP, deck or discovery notes (PDF, Word, PowerPoint, text, Markdown, CSV) and adds each file's text to Requirements, under a `--- filename ---` header. Research customer and Draft with Claude both read Requirements. Up to 60,000 characters per file; the full KnowBe4 BRD is about 33,000.
- **Shared `/api/build/upload`**, also used by the Build Demo page:
  - reads **PowerPoint (.pptx)** slides, by parsing the slide XML (no new dependency)
  - includes **Word tables**, where BRD requirements usually live
  - accepts an optional `max_chars` (default 15,000, up to 100,000)
  - reads up to 60 PDF pages (was 20)

### Fixed
- PDF text now comes from `pypdf` (added to `web-ui/requirements.txt`), falling back to PyPDF2. PyPDF2 split the KnowBe4 BRD one word per line and broke words ("Short-T erm").
- Research customer now reads up to 60,000 characters of Requirements (was 30,000).

---

## 2026-11-05 — Update Rev Intel: Research customer

### Added
- **Research customer** button at the top of the Update Rev Intel page. From the customer name, plus the use case and requirements if they're entered, it suggests the industry, audience, products and list prices (core / dropped at renewal / new), regions and segments, the story (problems, worst segment, counter-trend, root cause, leading indicator) and team structure notes.
  - Only empty fields are filled. Prefilled fields are highlighted until you edit them.
  - A "Why these answers" panel shows the reasoning, a confidence rating per area (pricing is usually low) and the sources.
  - It takes about a minute and doesn't touch the org. Verified live on Zendesk and KnowBe4.
- **`revintel/research.py`** uses the web UI's DuckDuckGo search, then Claude (`claude-opus-5-5`, medium effort). The story is framed as a demo hypothesis, and the company's employees are never named.
- **`revintel/llm.py`** holds the shared Claude calls and credentials (moved out of `draft.py`, which now uses it).

### Fixed
- `researcher.py`: one search with no results (`ddgs` raises "No results found.") ended all research, including `/build-demo`'s story research. It now falls back to the HTML search.
- Update Rev Intel page: saved regions and segments weren't restored when a demo folder was reopened. Product names are now escaped in the products table.

---

## 2026-11-04 — Zero-click Salesforce org setup

> Tested end to end on the AIO Dev org with throwaway apps (all removed): deploy → wait → AIO login with no secret → Data Cloud exchange, Semantics, Bulk Ingest API → profile save and refresh; MCP app login → MCP `initialize` 200 → refresh with no secret; updating a secret-requiring app keeps its consumer key. Ingest connector creation via the API was tested separately (schema registered). The Web UI button and the `setup.py` prompts have been checked (page renders, JS parses, routes respond) but not clicked through against an org.

### Added
- **`org_bootstrap.py`** — sets up a Salesforce org for AIO with only browser logins: Salesforce CLI login, deploys or reuses the two AIO External Client Apps (REST + MCP), reads their consumer keys, waits until they're live, runs the AIO OAuth login with no secret, finds or creates the Ingest API connector, and saves the profile. Registers `tableau-next-pilot` in Claude Code with the MCP app's key.
- **/setup Step 4-Auto** — the default Salesforce path. The manual ECA steps are kept as a fallback.
- **Web UI setup wizard: "Set Up My Org Automatically"** — the main path on the Salesforce step. It runs the same steps (`/api/setup/auto/login|apps|wait|authorize`), then the MCP login, and offers to update an existing app AIO can't use. Manual setup is collapsed behind "Set up manually instead" (it opens by default for connections that were set up by hand).
- **One-org guidance** — `/setup`, `setup.py` and the Web UI tell the user to sign out of every other Salesforce org and log into only the target org before the browser logins. The automatic setup stops if the AIO login lands in a different org than the CLI login, and a "Cross-org" error now explains the fix.
- **`setup.py`** — offers automatic setup before the manual Connected App prompts.

### Fixed
- `setup.py` created connectors with `connectorType: "INGEST_API"`; the API takes `"IngestApi"`.
- `setup.py` sent an empty `client_secret` on refresh; it's now left out when blank (needed for no-secret apps).
- `oauth_flow` timeout now explains that `invalid_client_id` in the browser means the app is still activating.
- Web UI setup page always opens the wizard. A "Form" choice saved in the browser by an older version left users stuck in the old form view (its toggle is hidden), which has no automatic setup.
- Web UI "Save & Return" and "Test Connection" no longer re-save the manual form over an automatically configured connection. They used to put back the login URL and any stale secret, which would break a no-secret app.

---

## 2026-11-04 — /update-rev-intel skill + revintel engine

> Generalised from the KnowBe4 Revenue Intelligence rebuild. Regression-checked: the KnowBe4 demo regenerated through the new package produces an identical plan (all accounts, opportunities, line items, contacts, activities) and identical quotas (180 rep-months). `inspect` and `refresh --plan` run against the Tab Next & Slack org; `apply` / `team` write paths are the same code that loaded the KnowBe4 data, but haven't been run through the new CLI yet.

### Added
- **`/update-rev-intel`** — tailors a shared demo org's Revenue Intelligence data (Revenue Insights + Einstein Account Management) to a customer and use case: inspect → design the story with the SE → plan → apply → team/quotas → refresh → verify, plus a date refresh.
- **`revintel/` engine** (`python3 -m revintel demos/{slug} <command>`), built for both the skill and the web UI (non-interactive, JSON outputs in `out/`):
  - `inspect` — read-only org survey: Revenue Intelligence apps and duplicates, refresh chain, EAM wizard filters, stages per record type, price books, renewal fields, forecast types, territory models, who shows under the sales leader in Revenue Insights, scheduled Apex, pool size. Warns on the known traps.
  - `plan` — deterministic generator (culprit / moderate / counter-trend segments, accelerating ramps, product churn as a leading indicator, co-terms, forecast-window renewals, gap fillers) with story stats (`--json`) and config validation that names every unfilled setting.
  - `apply` — checkpointed, insert-only sf CLI bulk loads with CSV backups; owner moves; pool record type; territories created parents-first.
  - `team people | reassign | quotas` — fictional personas, lead roles under the sales leader (forecast manager each), other demos' opps moved off the team, monthly quotas for role and territory forecast types (ATR due + run rate, floor, story stretch).
  - `refresh` / `reset` — `crma_refresh.py` chain; reset + `apply --today` re-anchors dates.
- **`revintel/config_template.py`** — the per-customer config (Python or `config.json`).

- **Web UI: Update Rev Intel Data** — a home-page card ("Tools & Skills") and a sidebar link open a Q&A page that captures the skill's design answers (customer, use case, requirements, org, products, story, team, forecast window) into `demos/{slug}/rev_intel_request.json`. It runs the engine with live output: Inspect (read-only, with warnings), Plan, then users and lead roles, data load, other demos' deals, quotas, and refresh. Every org write needs a confirm click, and the server refuses unconfirmed writes. The whole flow runs in the UI:
  - **Draft with Claude** writes the customer config and pool from the answers plus the org facts, and validates it by running `plan` (one automatic repair if it fails).
  - **Review** shows the segments and their story roles, who appears under the leader, products (core, dropped, new, created by the build), Claude's assumptions and questions, and story stats.
  - **Revise draft** takes the SE's requested changes.
  - **Build everything** runs users and lead roles → data → other demos' deals → quotas → refresh, stopping at the first failure.
  - **EAM Reconfigure answers** are shown when the filters need changing.
- **`revintel draft`** — Claude (`claude-opus-5-5`, adaptive thinking) drafts the config. It uses the UI's credentials: the Bedrock gateway via its `/invoke` format, else the Anthropic SDK with server-side refusal fallback. It repairs invalid JSON once and records assumptions and questions in `out/draft_notes.json`. Verified locally on a Zendesk test (≈4 min, valid on the first pass; revision run separately).
- **`revintel inspect` org facts** — users, record types, standard price book products, territories, the loss-reason dependent picklist, and candidate pool accounts (unused: no opportunities, contacts or cases).
- **`revintel apply` products step** — finds or creates Product2 and its standard price book entry for products without one.

### Docs
- CLAUDE.md: `/update-rev-intel` in "What this does"; `revintel/` in project structure.

### Not yet verified
- **Build everything** from the web UI hasn't been run against an org yet. Test it on a scratch org first, not a shared demo org.
- The Update Rev Intel page was tested through Flask's test client, not yet in a browser.

---

## 2026-11-04 — CRM Analytics refresh automation + Revenue Intelligence pitfalls

> Built during the KnowBe4 Revenue Intelligence demo rebuild on the Tab Next & Slack org (EAM + Revenue Insights). Groundwork for the upcoming `/update-rev-intel` skill.

### Added
- **`crma_refresh.py`** — refreshes CRM Analytics apps after CRM data changes. Discovers the recipe chain from the datasets the apps' dashboards use (walking back through the recipes that save them), then runs Data Sync and the recipes in dependency waves, stopping on the first failure. `--plan` previews the chain; `--skip-sync` runs recipes only. Tolerates transient network errors while polling.

### Docs
- **Known Pitfalls** — CSV uploads over CRMA datasets break them; EAM record-type filters live in the install wizard (fix with Reconfigure); Revenue Insights is role-based only; territory forecast-manager ordering; Opportunity business-process deploy; scheduled demo-refresh Apex; sf CLI body-less POST and bulk result shapes.
- **Project structure** — `crma_refresh.py` listed.

---

## 2026-10-30 — Sentiment fixes + viz pane fix (lessons from Tableau vibe-coding starter kit)

> Sentiment verified on Brad's org (Meridian story: 4 up-is-bad + 2 up-is-good metrics all correct). The `viz_builder.py` change is compile-checked only — template builds don't exercise it.

### Fixed
- **Tableau Next metric sentiment** — the REST metric POST never set `insightsSettings.sentiment`, so every metric defaulted to "up is good" (e.g. readmission rate rising was treated as positive by insights). Now mapped from `METRIC_CONFIG.sentiment`.
- **Pulse metric sentiment** — `up_is_bad` metrics fell through to `SENTIMENT_TYPE_UP_IS_GOOD` because only the legacy `down_is_good` value was checked. Now maps to `SENTIMENT_TYPE_DOWN_IS_GOOD`.
- **Viz `marks.panes.isAutomatic`** — `viz_builder.py` set it to `True` for charts without encodings (e.g. trend lines), which can render a default bar instead of the requested mark type. Now always `False`.
- **False "SDM query returned 0 rows" validation failure** — the post-build row count parsed queryv2 rows as dicts, but they come back as lists (`[[24000]]`), so every Tableau Next build reported 0 rows and failed one validation check. Now handles both shapes.

### Docs
- **Dashboard filter pitfall rewritten** — filter widgets are not unsupported; they need `source.id`, `receiveFilterSource` subscriptions, and a v67.0 (`minorVersion>=6`) POST to actually filter. Pending org verification.

---

## 2026-10-26 — Setup redesign, close-loop merge, native percentage formatting, MCP token fix (v2.9.0)

### Added
- **Setup hub-and-spoke** — Setup page redesigned from linear wizard to a hub with clickable connection cards. Users pick which connection to configure (Tableau Cloud or Salesforce) and only fill in that one. No more stepping through unrelated forms.
- **Format dropdown (Page 3)** — new "Format" column on the Metrics step with options: Percentage, Number, Currency, Score. Auto-defaults from metric type, user can override. Flows through to data gen and build pipeline.
- **Native percentage formatting** — rate metrics display as percentages natively on Tableau Next (`dataType: "Percentage"` on CLC POST) and CRMA (user XMD API `customFormat: "0.0%"`). No ×100 hack needed. Pulse remains UI-only (platform limitation).
- **Microphone dictation** — mic button on all free-text inputs (company, use case, audience, context, story summary) using Web Speech API. Toggle on/off, appends to existing text.
- **Post-build dimension validation** — checks the CSV for generic dimension values (e.g. "College 1", "Region 3") and flags them in the build log with sample values.
- **Checkpoint invalidation** — detects when the connection profile or build outputs change and auto-resets the checkpoint instead of silently skipping phases.
- **Close-loop Phase 6** — merged `feature/close-loop-phase6`: golden record targeting, record-level action triggers, close-loop UI page, `data_generator.py` reusable module, `ENGINEERING_GUIDELINES.md`.
- **CRMA `set_percentage_fields()`** — new function in `crma_uploader.py` that applies percentage formatting via the Wave user XMD API after dataset upload.

### Fixed
- **MCP token rotation** — `mcp_client.py` used `active_profile` (doesn't exist) instead of `active_salesforce` to save rotated refresh tokens. Tokens were silently lost after each use, requiring re-auth every time.
- **Token cache not cleared on re-auth** — OAuth endpoints now clear `_token_cache` when a new token is obtained, preventing stale cached tokens from being returned for 2 hours.
- **Profile creation on fresh Setup visits** — the Setup route auto-loaded the active profile and set `profileCreated=true`, silently skipping profile creation for new connections.
- **CRMA field name triple underscores** — fields like "Pell & First-Gen Status" produced `pell___first_gen_status` (rejected by CRM Analytics). Now collapses consecutive underscores.
- **Field name truncation** — long field names (40+ chars) now truncate at the last underscore boundary instead of mid-word.
- **Metric-to-measurement matching** — new 8-strategy cascade handles hyphens vs underscores, partial matches, suffix stripping, and fuzzy word overlap. Fixes 5/6 metrics failing on mismatched names.
- **Pulse Discover retries** — retries each metric with up to 3 rephrased question variants. Filters out "I don't have enough data" responses instead of including them in the walkthrough.
- **Concierge walkthrough honesty** — when MCP is unavailable, shows "not captured — run live in Concierge" instead of fabricated expected responses.
- **Generic dimension fallbacks** — smarter defaults by dimension type (College → real college names, Class → "Fall 2022/2023/2024") instead of "Dim 1, Dim 2".
- **`_log()` undefined** — replaced with `progress()` in checkpoint invalidation code.
- **`field_key` undefined** — stale variable reference in metric creation phase after matching refactor.
- **Setup dark mode text** — warning boxes now use amber text colors readable in dark theme.
- **Setup Pulse reference** — removed "Enable Tableau Pulse AI" from Salesforce spoke (it's a Tableau Cloud feature).

### Changed
- **Story prompt** — dimension values are now mandatory ("NEVER use numbered placeholders"). Quick research depth no longer says "use generic".
- **Launcher hardened** — pip install errors visible (not swallowed by `2>/dev/null`), venv health check tests all critical packages (flask, anthropic, pandas, requests, PyPDF2, docx).
- **PyPDF2 + python-docx** added to both root and web-ui `requirements.txt` for PDF/DOCX upload support.

---

## 2026-10-22 — Auto-deploy SDM business preferences, field descriptions, and sentiment via MCP (v2.8.0)

### Added
- **Phase 5b: SDM Enhancement** — new build phase after metrics creation. Uses MCP to automatically set measurement descriptions, labels, aggregation types, and sentiment; dimension labels and descriptions with actual dimension values; calculated measurement and metric descriptions; and business preferences. All deployed directly to the SDM — no manual steps required.
- **Phase 7b: Live Concierge testing** — new post-build phase that runs each walkthrough prompt against the live SDM via MCP `analyze_data` and captures real AI-generated responses. The walkthrough HTML now shows actual Concierge answers (with real numbers and segment names) instead of static template text. Falls back to static prompts when MCP is unavailable.
- **`generate_business_preferences()`** — new function in `builder.py` that produces intent-driven business preference lines matching Tableau's `# ` format. Generates jargon resolution, default query behaviors, metric relationships, sorting defaults, counter-trend guidance, and answer style rules.
- **7 new MCP client methods** — `update_business_preferences()`, `update_measure()`, `update_dimension()`, `update_calculated_measure()`, `update_calculated_dimension()`, `update_metric()`, `list_semantic_models()` in `mcp_client.py`.
- **Per-metric `base_range`** — story prompt now requires `[min, max]` decimal range per metric (e.g. `[0.10, 0.16]` for readmission rates). Eliminates the hardcoded `0.55-0.85` range that produced unrealistic values.
- **System field hiding** — Phase 5b automatically hides `cdp_sys_SourceVersion`, `DataSource`, `DataSourceObject`, `KQ_record_id`, `record_id`, `entity_id`, and `day_offset` so Concierge and the UI only show user-facing fields.

### Fixed
- **Generic dimension values ("Service Line 1")** — dimension values lookup is now case-insensitive and whitespace-normalized. Warns when falling back to generic placeholders.
- **Weak signal on "up_is_bad" metrics** — removed 0.3x dampener that made primary signal nearly invisible for metrics like readmission rates.
- **Column name mismatch causing NULL ingest** — consolidated schema registration and CSV ingest rename into single `clean_field_name()` function, preventing drift between the two algorithms.
- **Legacy sentiment normalization** — `"down_is_good"` auto-converts to `"up_is_bad"` at data gen time.

### Changed
- **Business preferences format** — switched from paragraph-style sections (`# COMPANY CONTEXT\n...`) to atomic one-instruction-per-line format matching Tableau's UI examples. Each line is an intent-driven instruction (jargon resolution, default behaviors, metric relationships) rather than a data dictionary restatement.
- **Walkthrough HTML** — Concierge section now shows live AI responses when captured; business preferences section shows "automatically deployed" when MCP was used. Both fall back gracefully when MCP is unavailable.

---

## 2026-10-21 — Z Layout template fixes, X-prefix ingest bug, dimension values (v2.7.2)

### Fixed
- **Trend line empty** — `Display_Date` SDM calc dim wasn't mapped in the template deployer's `field_map`, so the Trend_Line viz couldn't find its date field. Now mapped from `cp["display_date_api"]`.
- **Empty 3rd chart slot** — Z Layout template had 5 viz widget slots but only 4 viz definitions. `visualization_4` rendered as "Add Visualization". Template deployer now auto-generates `Detail_Bar_2` by cloning `Horizontal_Bar` with the first user dimension.
- **"Section Subheader" raw text** — Dashboard text widgets (`text_1` through `text_8`) weren't reached by `label_map` substitution. Added `label_map` and `detail_headers` params to `prepare_dashboard_payload()` — text now shows company name and metric-by-dimension headers.
- **Generic viz titles** — Viz labels were template defaults ("Trend Line", "Donut Chart"). Now set via `label_map` to meaningful titles like "30-Day Readmission Rate Over Time".
- **X-prefix bulk ingest bug** — Data Cloud auto-prepends `X` to schema fields starting with a digit (e.g. `30day_readmission_rate` → `X30day_readmission_rate`), but CSV upload headers weren't X-prefixed. Data for those columns silently ingested as NULL. Fixed in both `_clean_field_name()` and CSV column rename.
- **Generic dimension values in data** — `generate_data()` ignored `dimension_values` from the story config and fell back to hardcoded patterns, producing "Service Line 1, 2, 3, 4" instead of realistic values. Now reads story-generated values first.

### Changed
- **AIO Builder.app launcher** — no longer hardcodes `~/AIO-Analytics-Builder`. Auto-detects install directory from the `.app` bundle location, so it works from any folder.

---

## 2026-10-20 — CRMA golden template: complete field substitution (v2.7.1)

### Fixed
- **CRMA golden template** — all 5 golden metrics + 3 dimensions now map to the demo's actual fields, not just the first 2. Recursive `_sub_field_values` replaces field names in SAQL queries, lens source arrays, step `visualizationParameters` (plots, columnMap, dimensionAxis), and widget parameters — while preserving dict keys (widget/step names) to prevent duplicate widget errors.

---

## 2026-10-20 — Dark theme, design refresh, UX improvements (v2.7.0)

### Added
- **Dark/Light theme toggle** — sun/moon button in upper right of home page, persists via localStorage. Dark is default.
- **Dark theme for ALL pages** — Setup, Build, Demos, Connections all styled with dark glass cards, dark inputs, dark badges. Same layout, only colors change.
- **Premium animations** — staggered card entrance, 3D perspective tilt on hover, rotating gradient border on Build card, icon glow pulse, hero text fade-in, right panel slide-in.
- **Stats strip** — live stats under hero: Version, Demos Built, Metrics Created, Visualizations, Dashboards, Data Rows (from `/api/stats` endpoint).
- **High-res background** — dark blue silk wave image (Unsplash, Pawel Czerwinski) replaces pixelated stock chart. Layered with gradient orbs and ambient glow animation.
- **Gradient hero title** — "AIO Analytics Builder" cycles through blue → teal → purple over 6 seconds.
- **Colored card accent bars** — thin gradient line at top of each card (blue/teal/purple).
- **Claude AI section on Connections page** — manage API key in one place, auto-hides from Setup if already configured.
- **Copy buttons** (⧉) on setup guide for app names, callback URLs, connector names.
- **Guide expand/collapse** — click step titles to collapse/expand guide content.
- **Save & Finish Later** — on OAuth step, with amber callout about ECA activation delay.
- **Save at every step** — Tableau PAT and SF creds saved when clicking Next, not just on final save.
- **Org provisioning cards** — "Request Salesforce Org" and "Tableau Cloud Site" mini-cards with hover lift.

### Fixed
- **OAuth validation** — validates client_id and login_url before starting flow, clearer error messages.
- **Setup guide** — Click Create moved to step 6, step 10 MCP scopes on separate lines with complete instructions.
- **Update/Restart icons** — differentiated: download arrow for update, cycle arrows for restart.
- **Setup card** — always shows number 1 (not checkmark).

---

## 2026-10-20 — Viz/dashboard builder enhancements from Sales Insights patterns

### Added
- **Dual-axis template** (`viz_templates.py`, `viz_builder.py`, `style_defaults.py`): new `dual_axis` chart type — bar (primary) + line (secondary) over time with independent Y-axes, per-field mark types in `marks.fields`, per-field colors in `style.marks.fields`. Auto-recommended when `secondary_field` is present in metric config
- **Reference lines** (`viz_builder.py`, `style_defaults.py`): new `ref_lines` parameter on `build_viz_payload()` — pass `{field, function, color, dash_style}` dicts to add Avg/Median/Min/Max reference lines to any chart
- **Dynamic token text widgets** (`dashboard_builder.py`): new `build_dynamic_token_text_widget()` — creates text widgets with live BAN values from SDM calc fields that update with dashboard filters
- **`componentVisibility` wired into all metric widgets** (`dashboard_builder.py`): REST `build_dashboard_payload()` now accepts `sdm_id` + `component_visibility`; MCP templates (`build_z_layout_ops`, `build_perf_overview_ops`) now pass their defined visibility configs through to widget parameters
- **`DEFAULT_COMPONENT_VISIBILITY` / `DEFAULT_COMPONENT_VISIBILITY_WITH_CHART`** constants in `dashboard_builder.py`
- **`axis_field_entry()` enhancements** (`style_defaults.py`): new `is_visible` and `title_text` keyword args for hidden axes and custom axis labels (backward-compatible)
- **Dual-axis `marks.fields` validation** (`viz_validator.py`): validates per-field type and stack config

### Patterns reference
- Analyzed `Sales_Insights_Standalone_package.json` (80+ vizzes, 12 dashboards, 11 DOs, ~300 calc fields)
- Extracted reusable patterns into `demos/sales_insights_packages/PACKAGE_PATTERNS.md`

---

## 2026-10-19 — /close-loop + /studio integration, measurement PUT fix

### Added
- **`/close-loop` command**: deploys Salesforce Flows that create follow-up records (Tasks/Case/Campaign) from a demo's at-risk finding, with Slack or Chatter notifications. The audience fires it during the demo — Claude Code isn't involved at demo time. Lifecycle: preflight → plan → build → test → reset → remove
- **`/studio` command**: generates Tableau Studio Agent skills (aio-story, aio-autobuilder, aio-audience) pre-loaded with a demo's story. Works on any AIO demo, outside CSV, .hyper/.tdsx, or published datasource. Standalone — no org needed
- **`studio_skills.py`**: engine for /studio — story derivation (reuses close_loop.analyze_story), demo-story.md rendering, skill folders + install.sh, walkthrough Section 8, custom-skill validation
- **`close_loop.py` + `close_loop_flows.py`**: engine for /close-loop — story analysis, Flow XML generation, Metadata API deploy, walkthrough Section 7
- **`setup_slack.py`**: Slack ID configuration for /close-loop (per-profile, IDs only, no secrets)
- **`ROADMAP.md`**: tracks planned work (Web UI wiring, CRM Actionability integration, Agentforce trigger, studio build-flow integration)
- **`cp["story"]` saved on every build**: all output modes now save story metadata to the checkpoint so /close-loop and /studio work later without re-asking
- **`sidekicks/studio/skills/`**: three Tableau Studio Agent skill templates with reference docs

### Fixed
- **Measurement/dimension PUT 400**: was using `apiName + "__c"` as `dataObjectFieldName` but the apiName has a numeric suffix that doesn't match the DLO field. Now stores the real `dataObjectFieldName` from the DO GET response in `measurement_dof_map` / `dim_dof_map` and uses those in PUT payloads. Fixed in both demo scripts and `build-demo.md`
- **CRM upserter FLS**: new External ID fields get no field-level security for the running user. `grant_field_access()` now creates a Permission Set to fix it, but is non-fatal — warns on failure and lets the upsert try anyway

### Integration decisions (from jzitko handoff)
- Close-loop: will integrate into CRM Actionability question for Tableau Next builds (future)
- Studio: standalone command only, not wired into /build-demo flow yet
- Walkthrough Sections 1-6 untouched (no hand-off line in Section 3)
- Slack config stored per-profile (same as Tableau/Salesforce credentials)

---

## 2026-10-19 — MCP dashboard builder, installer UX, build pipeline fixes (v2.6.0)

### Added
- **Full MCP dashboard builder**: vizzes created via MCP slim spec (line, bar, multi-line with proper field bindings), dashboard assembled with upsert + place_widget_on_page pattern (metrics, filters, vizzes in Z layout)
- **Dashboard filters**: 3 auto-selected dimension filters with labels, placed via MCP
- **Post-build validation**: 7 checks verify SDM data, metrics, Display Date, vizzes, dashboard, data object after every Tableau Next build
- **Build log persistence**: every build writes a `_build.log` file; "Log" button on My Demos opens it
- **Delete with remote cleanup**: checkbox to delete Tableau Cloud/Next assets alongside local folder
- **Restart button**: in-app server restart next to update button — no Terminal needed
- **Flask auto-reloader**: server auto-restarts on code changes after git pull
- **One-line installer**: `curl | bash` with Desktop shortcut and Gatekeeper bypass
- **Getting Started guide**: collapsible panel on home page with 3-step walkthrough
- **AI Configuration in Setup**: required field with `claude setup-token` instructions, OAuth token (Bearer) support
- **File upload**: PDFs, DOCX, TXT, CSV, screenshots extracted and fed to AI story generation
- **Input limits**: demo name 40 chars, field names 40 chars (Data Cloud limit)
- **Retry + Back buttons**: on build progress step for error recovery

### Fixed
- **MCP viz UNKNOWN_EXCEPTION**: was using wrong param names (`semanticModelIdOrName` → `semanticModelName` + `semanticModelLabel`), calc dim `Display_Date` as DO field (needs raw date), and `legends` in spec (server auto-handles)
- **MCP response parsing**: double-nested JSON (`defaultExc` containing JSON string) now correctly unwrapped
- **MCP dashboard widgets**: `upsert_*_widget` only creates definition — must follow with `place_widget_on_page` to position on canvas
- **MCP auth refresh**: removed `code_verifier` from refresh token grants (was causing "unexpected code verifier" 400)
- **OAuth token support**: `sk-ant-oat01-*` tokens route to `Authorization: Bearer` header, not `x-api-key`
- **Schema field names**: truncated to 40 chars, reserved prefixes stripped (`salesforce_`, `tableau_`, etc.), special characters removed
- **Schema PUT**: skip existing schemas entirely (reserved field double-bind), always submit new schema only
- **Duplicate profiles**: fixed apostrophe slug difference creating two profiles with same label
- **Setup wizard**: form mode hidden, edit loads correct profile, MCP auth in Step 3, smart verify hides irrelevant tests
- **Connection checks**: red/green/gray states with MCP error tooltips

---

## 2026-10-19 — Feature parity: Advanced Mode, Research Depth, full output options (v2.5.0)

### Added
- **Advanced Mode** in Build wizard: collapsible section with Data History (6/12/24/36 months), Time Grain (daily/weekly/monthly), Signal Severity, Signal Onset, Signal Shape (accelerating/ramp/step), and Supporting Metric Strength — all wired through to data generation.
- **Research Depth** toggle: Quick (fast defaults) vs. Detailed (deeper company research, 5 metrics, real dimension values). Passed to both story generation and build start.
- **Brand Colors**: primary and secondary hex color pickers with live preview, applied to viz style overrides and dashboard background tints (auto-blended 90% toward white).
- **CRM Actionability**: checkbox creates real Salesforce Account records linked to analytics fact data via `crm_upserter.py` (External ID field, batch upsert).
- **Pulse Dashboard**: checkbox publishes a `.twb` workbook with embedded Pulse metric tiles via `twb_builder.py`.
- **Dashboard Template** selector: Z Layout (MCP), Performance Overview, or Standard (REST fallback).
- **CRMA output**: checkbox uploads dataset to CRM Analytics via `crma_uploader.py`.
- **Build summary panel**: green success panel on completion with checklist of all outputs created.
- **Enriched walkthrough .docx**: full CLAUDE.md format — Demo Scenario (About + Audience & Story), Metrics Reference (What it measures + Why it matters), Click Path or Concierge Prompts with drill-down steps, Goal Lines (Pulse), Business Preferences (Next).
- **File upload**: upload call transcripts, meeting notes, screenshots, PDFs, or any supporting documents. Extracted text is passed to AI story generation for context-aware demo design. Supports PDF, DOCX, TXT, CSV, and image files.

### Fixed
- Signal ramp now supports all three shapes: `accelerating` (quadratic), `ramp` (linear), and `step` (threshold at 30%).
- Data generation uses configurable onset/duration instead of hardcoded `-3`/`3`.
- **macOS Gatekeeper**: one-line remote installer (`curl | bash`) bypasses Gatekeeper entirely. `QUICK_START.txt` always opens (no quarantine on `.txt`). `Install AIO.command` auto-strips quarantine from all files on first run. Three install paths documented: one-liner, zip + Terminal, VS Code CLI.
- **Remote installer creates launcher**: `install_remote.sh` now creates `AIO Builder.command` in the install directory AND a Desktop shortcut so users can relaunch with a double-click.
- **Chat API key save without profile**: the Anthropic API key (for the Ask Claude chat) can now be saved even before creating any connection profiles — new users no longer get "No active profile found" when entering their API key.
- **Auto-restart on update**: clicking the update button now automatically restarts the server after pulling new code. The UI shows "Restarting..." and auto-reloads when the server is back — no manual Ctrl+C needed.
- **Chat widget auto-hides**: the Ask Claude button is hidden until an API key is configured. No more broken chat state for new users.
- **AI Assistant API key in Setup**: Anthropic API key field added to the Setup page under an "AI Assistant" section with save + status badge.
- **Getting Started guide**: new collapsible panel on the home page walking users through the 3 steps (Setup → Build → Present).
- **Collapsible "What's New"**: the changelog panel is now collapsible to save space on the home page.
- **Post-build validation** (Phase 8): after Tableau Next builds, automatically verifies SDM data query (row count), each metric exists, Display Date calc dim is present, each viz has a valid dataSource, dashboard exists, and runs a semantic query to confirm data flows end-to-end. Results logged with ✓/✗ in the build log.
- **Persistent build log**: every build writes a `{slug}_build.log` file. "Log" button on My Demos page opens it in a new tab for debugging.

---

## 2026-10-18 — MCP integration, setup guide improvements, OAuth fixes (v2.4.0)

### Added
- **MCP HTTP client** (`web-ui/mcp_client.py`): direct HTTP connection to the Tableau Next MCP server (140 tools) — no Claude Code CLI needed. Authenticates via MCP ECA OAuth, sends JSON-RPC over Streamable HTTP, handles SSE responses and session management.
- **MCP OAuth flow** (`/api/oauth/mcp`): separate OAuth authorization for the MCP ECA with `mcp_api refresh_token` scopes. "Authorize MCP" button in Setup with prominent blue callout box.
- **MCP in build pipeline**: builder auto-detects MCP availability and uses it for viz/dashboard creation (slim specs, Z layout). Falls back to REST if MCP unavailable.
- **MCP readiness check**: Connections page verifies MCP auth against the live org on Test Connection.
- **Full MCP setup guide**: Setup wizard Step 2 and form mode Step 6 include complete MCP ECA creation instructions — every click, scope, checkbox, and security setting spelled out.
- **Collapsible guide sections**: Steps 1-6 in the form mode guide panel are collapsible with blue/gray expand icons.
- **Copy buttons**: copyable values (app names, callback URL, connector name) have ⧉ buttons that copy to clipboard.
- **MCP Consumer Key + Secret fields**: added to both wizard Step 2 and form mode with tooltips.
- **MCP checklist**: wizard Step 2 has a 3-item MCP checklist (activate server, create ECA, paste key).

### Fixed
- **OAuth scopes per ECA**: `oauth_flow.py` now accepts custom `scopes` parameter. MCP OAuth sends `mcp_api refresh_token` instead of the main ECA's 5 scopes — fixes `OAUTH_APPROVAL_ERROR_GENERIC`.
- **OAuth port reuse**: added `SO_REUSEADDR` to the callback server — fixes `[Errno 48] Address already in use` on retry.
- **MCP refresh token rotation**: client saves rotated tokens on each auth call so they don't expire between uses.
- **Expand/collapse icons scoped**: only top-level step titles show expand/collapse arrows, not nested bold text.
- **Tableau Next Beta references**: updated from `tableau-next-pilot` to `Tableau Next Beta` throughout the UI to match the current Salesforce MCP server name.

---

## 2026-10-18 — Build pipeline fixes, connection management, delete demos (v2.3.0)

### Added
- **Demo Name field** — Build Demo Step 1 now has a "Demo Name" field so builds create unique workspace/SDM/stream names (e.g. "Diversify UI Test" creates `diversify_ui_test` assets)
- **New/Existing Demo toggle** — Step 1 has a toggle to select a previously built demo, auto-populating company name and notes for rebuilds
- **Destination Org picker** — Step 4 shows all connection profiles as radio buttons so users choose which org to build to
- **Delete button on My Demos** — each demo has a red Delete button with confirmation dialog
- **Ingest API connector field** — Setup form mode now has Ingest API Connector Name and Data Cloud Domain fields with tooltip guidance
- **Tableau Next prerequisites** — Step 4 output card lists required org setup (Data Cloud, Tableau Next, AI features, Ingest API connector)
- **Connection name on Setup** — Step 0 asks users to name the connection before configuring it
- **Profile creation API** (`/api/setup/create-profile`) — creates or switches to a named profile
- **Edit button on Connections** — opens Setup with the profile pre-loaded in form mode, showing only relevant sections (hides Tableau Cloud for SF-only profiles)
- **Readiness checklists** — Connections page shows green/gray checkmarks for ECA, OAuth, Ingest API, Data Cloud per profile; Ingest API and Data Cloud verified against live org on Test
- **OAuth propagation note** — Setup Step 3 warns that new ECAs can take up to 10 minutes to become active

### Fixed
- **Config save destroying profiles** — `save_config` was writing flat dict over entire `config.json`, wiping all profiles. Now properly updates only the active profile within the profiles structure.
- **Schema registration** — field names and labels now lowercase with no spaces; `isPrimaryKey` removed from schema fields (only valid in stream fields)
- **Stream creation** — DLO field representations now only include PK field (other fields auto-discovered from schema); 5-second propagation delay after schema PUT
- **Bulk Ingest object name** — was using DLO name, now correctly uses schema name
- **Data Object creation** — added required `label` field
- **Viz field mapping** — field_map now uses base field names (not DO apiNames); system dimensions filtered out; `recommend_dashboard_vizzes` used for template selection
- **Form mode test buttons** — added `Content-Type: application/json` header
- **Connector auto-discovery** — always discovers connector from live org instead of relying on stale config IDs

---

## 2026-10-18 — Full build pipeline wired into Web UI (v2.2.0)

### Added
- **Build orchestrator** (`web-ui/builder.py`): complete build pipeline running in a background thread with SSE progress streaming. Supports all four output modes: CSV, Tableau Pulse, Tableau Next, and CRM Analytics.
- **AI story generation** (`/api/build/generate-story`): Claude API generates story summary, signal design, dimensions, and full `metric_config` from company + industry + use case inputs. User reviews and edits before building.
- **Data generation engine**: creates synthetic data with engineered signals (accelerating ramp), per-segment multipliers, counter-trends, noise scaling, and self-healing `Day_Offset` column. Cross-product of all dimension combinations ensures every filter path has data.
- **Pulse build pipeline**: publish `.hyper` → create metrics with 2026.2 payload format → self-healing `.tdsx` conversion → group creation → subscriptions → walkthrough `.docx`
- **Tableau Next build pipeline**: schema registration → data stream creation → DLO polling → bulk ingest → workspace + SDM + DO creation → measurement updates → Display Date calculated dimension → CLC + metric creation → viz creation (via `viz_builder`) → dashboard assembly → workspace asset linking → walkthrough `.docx`
- **CRMA build pipeline**: dataset upload via `crma_uploader` → walkthrough `.docx`
- **Walkthrough document generation**: creates `.docx` with Demo Scenario, Metrics Reference, and platform-specific sections (Click Path for Pulse, Concierge Prompts for Next)
- **OAuth flow wired to web UI**: "Run OAuth Flow" button in Setup Step 3 now opens the browser, captures the auth code, exchanges tokens, and saves the refresh token — no CLI needed
- **OAuth propagation note**: Step 3 now includes a note that new ECAs can take up to 10 minutes to become active

### Changed
- **Build wizard Steps 2-3**: now call Claude API to generate story + metrics, displayed in editable fields. Metrics table populated from AI output, fully editable before building.
- **Build wizard Step 5**: sends real build config to `/api/build/start`, shows live SSE progress with phase names and percentages
- **Card subtitle text**: dark gray inside glass cards for better readability

---

## 2026-10-17 — Web UI polish: frosted glass, guided setup, version checking, walkthrough links

### Added
- **Frosted glass design** — all cards, accordions, panels use translucent `backdrop-filter: blur` with 16px rounded corners; analytics background image at 50% opacity behind content
- **Platform selection on Setup** — new Step 0 lets users choose which platforms to connect (Tableau Cloud, Tableau Next & Data Cloud, CRM Analytics) before entering credentials; stepper adapts dynamically
- **Side-by-side setup guides** — Steps 1 (Tableau PAT) and 2 (Salesforce ECA) now show the form on the left and a scrollable step-by-step instruction panel on the right with numbered walkthrough
- **Version checking** — `VERSION` file tracks current release; `/api/version` compares local vs `origin/main` on page load; update button turns blue with pulsing glow when outdated; red version text + dismissable banner notification when behind
- **Update button** — refresh icon in sidebar header runs `git pull --ff-only`, prompts to reload
- **"Ask Claude" label** — text label next to the chat bubble so new users know what it does; fades out when chat panel opens
- **Walkthrough doc links** — My Demos page shows clickable links to each demo's `.docx` walkthrough; opens directly in Word/Pages (not browser download)
- **Open Folder** — My Demos "Open Folder" button now actually opens the demo directory in Finder via `/api/demos/{slug}/open`
- **Changelog panel** — home page right sidebar shows the 5 most recent changelog entries with dates and bullet points
- **Contextual guidance** — home page header text adapts based on connection state (nothing connected → both connected) with blue hyperlinks to next action

### Changed
- **Connections page** — reorganized from per-profile accordions to platform-grouped sections (Tableau Cloud / Salesforce & Data 360 / MCP); profiles only appear under platforms they have configured
- **Home page** — two-column layout with numbered workflow tiles (1-Setup → 2-Build → 3-Demos), Tools & Skills section, GitHub link, and expanded description
- **Sidebar nav** — reordered with "Get Started" (1-2-3 step numbers) and "Manage" section labels; increased max content width to 1200px
- **My Demos** — removed Refresh Dates button (self-healing dates handle this)

### Fixed
- Chat bot Bedrock gateway: switched from streaming `invoke-with-response-stream` (binary event format) to non-streaming `/invoke` to fix parsing errors

---

## 2026-10-16 — AIO Web UI (v2.0)

### Added
- **AIO Web UI** (`web-ui/`): a local web server that provides a visual, browser-based experience for AIO Analytics Builder — no VS Code or Claude Code required. Run `python3 web-ui/app.py` or double-click `AIO Builder.command` to launch.
  - **Home page**: action cards for Build Demo, My Demos, Setup, and Connections
  - **Build Demo**: 5-step wizard (Company → Story → Metrics → Output → Build) with a Wizard/Form toggle — wizard walks through one step at a time, form shows everything at once for power users. Fields sync between modes.
  - **Setup**: guided configuration with tooltip help icons on every field explaining exactly where to go and what to click in Tableau Cloud and Salesforce Setup (PAT creation, ECA setup, OAuth scopes, etc.). Includes an ECA checklist with checkable items. Wizard/Form toggle here too.
  - **Connections**: collapsible accordion cards per connection profile (e.g. "Torpey's House of Data", "Tableau Next"). Auto-fetches live data on page load — Pulse API status, datasource/workbook counts, SF username, Data Cloud domain, workspace/SDM counts, ingest connector status. Profile switching built in.
  - **My Demos**: lists all demos from `demos/` with checkpoint data (company name, build type, phases completed)
  - **Chat bot widget**: floating chat bubble (bottom-right corner, every page) powered by the Claude API. Auto-detects `ANTHROPIC_AUTH_TOKEN` / `ANTHROPIC_BEDROCK_BASE_URL` env vars for zero-config auth, falls back to `ANTHROPIC_API_KEY` or manual entry. System prompt loaded with live context (connected orgs, existing demos, available skills). Uses Bedrock `/invoke` format for gateway compatibility.
  - **SSE progress streaming**: build progress streams to the browser in real-time via Server-Sent Events
  - **Sidebar navigation** with live connection status dots (green/gray) for Tableau and Salesforce
- **One-click installer** (`install.py` + `Install AIO.command`): double-click to install everything — checks Python 3.10+, creates a `.venv`, installs all dependencies, creates `config.json`, generates an `AIO Builder.command` launcher, and opens the web UI. Detects existing AIO installations and preserves connections + demos (upgrade in place or copy data over).
- **`requirements.txt`**: added `flask`, `anthropic`, `python-dateutil` to project dependencies

### Architecture
- **Flask backend** (`web-ui/app.py`): routes for pages + REST API endpoints for connection testing, config saving, profile switching, build orchestration, and Claude chat
- **Plain HTML/CSS/JS frontend**: no build step, no npm, no React — just Jinja2 templates and vanilla JS. Professional, clean design with dark sidebar nav.
- **Reuses existing AIO modules**: imports `connections.py` directly for auth, profile management, and live connection testing. The web UI is a presentation layer over the same Python backend.

### Context
- Core SEs and non-power-users need a friendlier interface than VS Code + Claude Code CLI. The web UI makes AIO accessible to anyone who can open a browser — guided setup, visual build wizard, and a chat assistant for questions.

---

## 2026-10-16 — Layout alignment for /transfer-assets

### Added
- **Step 6b — Layout Alignment** in `/transfer-assets`: after deploying a dashboard to a target org, the command now reads the source dashboard's exact widget positions (row, column, rowspan, colspan) and applies them to the target dashboard via PATCH or MCP `update_dashboard`. Widgets are matched by viz/metric label; unmatched widgets are appended at the bottom.
- **Automatic grid scaling**: handles source dashboards with varying column counts (48, 72, or 91 columns) by proportionally scaling positions to the target grid. This fixes the layout drift seen in the Sales Insights clone (91-col source → 48-col target).
- **Multi-page support**: each page is aligned independently when source and target have matching page counts.

---

## 2026-10-13 — Auto re-auth on expired Salesforce refresh tokens

### Changed
- **`connections.py`**: `get_sf_token()` now detects expired/revoked refresh tokens (`invalid_grant`, 30-day idle TTL enforcement) and automatically triggers the OAuth browser flow to re-authenticate — no more crashes when a token goes stale. The new refresh token is saved back to `config.json` so subsequent calls work without re-auth.

### Context
- Salesforce enforces a 30-day idle TTL on refresh tokens starting Nov 4, 2026 (production). SEs who haven't run a demo in 30+ days will hit this. Previously this caused an unhandled `raise_for_status()` crash; now it opens the browser for a one-click re-auth.

---

## 2026-10-02 — REST PATCH viz styling + SDM replication patterns

### Added
- **Two-pass viz creation pattern** for Tableau Next: MCP `create_visualization` for structure, then REST PATCH for full styling (dual-axis, per-field colors, continuous palettes, hidden axes, mark sizes, reference lines, axis titles)
- **SDM replication workflow** for `/transfer-assets`: create SDM with DOs inline, HTML-decode expressions, field apiName translation by `dataObjectFieldName`, dependency-ordered creation (params → calc dims → calc meas → metrics → relationships)
- **Dashboard assembly best practices**: `cellSpacing: 4` with gutters, metric/text widgets via `add_widget_to_dashboard`, section gaps between widget groups
- 12 new Known Pitfalls covering REST PATCH gotchas, MCP BasicViz limitations, calc field level requirements, SDM replication HTML encoding, auto-generated apiName instability, and dashboard widget creation constraints

### Key discoveries
- `PATCH /services/data/v66.0/tableau/visualizations/{id}?minorVersion=12` accepts the FULL viz spec — enables programmatic dual-axis, per-field mark colors, and all style properties that MCP's slim spec cannot express
- `edit_visualization` MCP tool only supports `changeMarkType` (global, not per-field) — REST PATCH is the correct tool for all viz styling
- `negativeValuesFormat: "NegativeSign"` is rejected by the PATCH endpoint — must omit
- SDM field apiName suffixes are not stable across delete/recreate cycles

---

## 2026-09-24 — UX: clickable buttons replace "type next" in /setup

### Changed
- **`/setup` wizard**: all "type next" / "say go" / "type done" prompts replaced with `AskUserQuestion` clickable buttons. Users now click contextual options (e.g. "App created — ready to continue" / "I need help") instead of typing free text.
- Added UX rule section at top of `setup.md` enforcing this pattern for all future step-by-step flows.

---

## 2026-09-21 — Tableau Next MCP integration + MCP Build Guide

### Added
- **MCP_BUILD_GUIDE.md**: comprehensive guide for building Tableau Next demos using the `tableau-next-pilot` MCP server, covering every phase from data upload through dashboard creation
- **MCP setup in `/setup`** (Step 4d): optional guided setup for the Tableau Next MCP server — org permission enablement, ECA creation with `mcp_api` scope, `claude mcp add` command, and connection verification
- **DDI Franchise Performance v2 demo**: full end-to-end MCP build (31,500 rows, 7 metrics, 4 vizzes, dashboard with 7 widgets + 3 global filters, business preferences, 7 live Concierge responses)
- **MCP vs REST comparison doc**: quantified efficiency gains — 80% less code, 5x more assets, zero manual post-build steps, 1,399 lines of shared library code eliminated
- **Concierge Q&A capture via MCP**: `analyze_data` tool replaces manual Concierge testing for Tableau Next demos, equivalent to Pulse BAN/Brief API flow

### Key MCP advantages documented
- `create_visualization`: slim ~10-line specs replace 400+ lines of VizQL payload construction (viz_builder.py, viz_validator.py, style_defaults.py all unnecessary)
- `update_semantic_model(businessPreferences=...)`: programmatic business preferences (was UI-only manual paste)
- `add_semantic_model_metric`: 1 call per metric with nouns + insights inline (was 3 calls: CLC + metric + noun PUT)
- `add_global_filter_to_dashboard`: dashboard filters work via MCP (400 errors via direct REST)
- `analyze_data`: live Concierge response capture for walkthrough .docx

### Notes
- MCP is Tableau Next only — Pulse, CRMA, .twb, .docx generation unchanged
- MCP is currently in pilot (`TableauPilotMCPServerEnabled` permission required)
- Direct REST approach remains the fallback for non-MCP orgs

---

## 2026-09-17 — /transfer-assets: auto-create data infrastructure in target org

### Added
- **Automatic data infrastructure creation** in `/transfer-assets`: when the target org doesn't have a matching DLO, the command now auto-creates it (schema registration, stream creation, bulk ingest) instead of requiring a separate `/build-demo` run first.
- **Data download from source org**: always pulls data directly from the source org via Data Cloud Query API — works regardless of whether the demo was built by this tool. No dependency on local CSV files.

### Changed
- `/transfer-assets` prerequisites relaxed: target org only needs Data Cloud + ingest connector configured, not a pre-existing DLO/stream.

---

## 2026-09-11 — Standardized walkthrough .docx format + Pulse Discover Questions

### Added
- **Pulse Discover Questions phase** (Phase 4b): sends 8-12 demo story questions to the Pulse Discover (Brief) API at build time and captures live AI responses. These become a dedicated section in the .docx with real Ask/Expected response pairs.
- **Setting Up Goal Lines section** in .docx: auto-generated from METRIC_CONFIG goal definitions with field-to-metric mapping and UI instructions.

### Changed
- **Walkthrough .docx structure standardized** across all build types with a section-by-section specification:
  - Pulse: Demo Scenario → Metrics Reference → Demo Click Path (Action/Audience sees) → Pulse Discover Questions (Ask/Expected response) → Setting Up Goal Lines
  - Next: Demo Scenario → Metrics Reference → Concierge Prompts (Ask/Expected response) → Business Preferences
  - CRMA: Demo Scenario → Metrics Reference → Demo Click Path
- **Label rules formalized**: "Action:" / "Audience sees:" for UI navigation (click paths); "Ask:" / "Expected response:" for AI Q&A (Concierge, Pulse Discover). Never mix them.
- **`/build-demo` skill**: when user selects `pulse` output mode, immediately ask whether to also create a Tableau Dashboard (Step 5a).

---

## 2026-08-27 — Tableau Dashboard Builder (.twb workbook generation)

### Added

**`twb_builder.py` — programmatic Tableau workbook generation and publish**

Generates valid `.twb` XML workbooks from a config dict and publishes them to Tableau Cloud via `server.workbooks.publish()`. No Tableau Desktop required — the XML is hand-authored using patterns reverse-engineered from Desktop-saved reference files.

Key features:
- Live `sqlproxy` connection to already-published datasources (no embed)
- Embedded Pulse metric tiles — live KPI cards with BAN, comparison, sparkline
- Multiple chart types: horizontal_bar, bar, line, multi-line (color split), dual_axis (bar+line combo)
- Auto-adapting dashboard layouts: 2×2 grid, side-by-side, 2+1, 3+N patterns
- Global dimension filters wired to all worksheets
- Brand-colored title text
- Deterministic UUIDs for idempotent rebuilds

Dashboard components:
- Filter row (all dimension fields as dropdown filters)
- Styled title zone (brand-colored text)
- Pulse metric tile row (renders live from Pulse metric IDs)
- Viz content grid (auto-layout based on worksheet count)

Integration:
- Added as optional Phase 5 in `/build-demo` for Pulse demos (y/n prompt)
- `get_datasource_content_url()` handles Tableau's timestamp-appended content URLs
- Requires "Allow Tableau-built extensions" in site Settings → Extensions for Pulse tiles

### Fixed

- Pulse Discover AI: documented that "Enable In-Region Model Requests Only" in the backing Salesforce org blocks Tableau Pulse AI silently — disable to fix

---

## 2026-08-06 — Add /transfer-assets Command (Cross-Org Dashboard Deployment)

### Added

**`/transfer-assets` — new skill for moving Tableau Next dashboards between orgs**

Packages a dashboard from a source Salesforce org and deploys it to a target org using the Tableau Next Package & Deploy API (`next-package-deploy.demo.tableau.com`). Solves the cross-org field name mismatch problem (auto-generated suffixes like `region6` vs `region1`) that previously made programmatic dashboard copying unreliable.

Key features:
- Guided flow: select source/target profiles, choose dashboard, deploy
- Automatic DLO name patching (source org UUID suffix → target org UUID suffix)
- "Create new" mode deploys a fresh workspace + SDM with correct field structure
- "Use existing" mode validates dependencies and builds a field mapping
- Package saved locally as `.json` for re-use if deployment fails

API endpoints discovered and documented:
- `GET /api/v1/dashboards/list` — list dashboards in connected org
- `POST /api/v1/dashboards/package` — async package job
- `POST /api/v1/deployment/deploy` — async deploy with workspace/SDM options
- `POST /api/v1/deployment/validate-requirements` — pre-flight validation

---

## 2026-08-03 — Always Build Dashboard + Fix PKCE Token Rotation

### Changed

**`/build-demo` skill — always create visualizations and dashboard for Tableau Next demos**

Previously the skill asked "Would you also like me to build a dashboard?" after creating the SDM and metrics. This resulted in workspaces appearing empty in the Tableau Next UI when users declined (or the question was skipped). Vizzes and dashboards are now always created — the workspace must have assets visible so the demo audience can see them.

### Fixed

---

## 2026-08-03 — Fix PKCE Token Rotation for Refresh Grants

### Fixed

**`connections.py` — PKCE `code_verifier` handling on refresh token grants**

Some Salesforce orgs reject `code_verifier` on refresh grants ("unexpected code verifier") while others require it ("invalid code verifier"). Previously the code tried without first, which worked — but on orgs with refresh token rotation enabled, the first attempt burned the single-use token before the retry could succeed.

**New behavior:**
- First call auto-detects whether the org requires or rejects `code_verifier` on refresh
- Saves the learned mode (`pkce_refresh_mode: "required" | "rejected"`) to the profile config
- All subsequent calls use the correct mode without probing, preventing token burn

This fixes `400 expired access/refresh token` errors on PKCE-enforced orgs with token rotation (e.g. Jordan's Tableau Next org pattern).

---

## 2026-07-21 — Self-Healing Dates Without Prep Flows

### Changed

**Pulse date refresh: replaced Prep flows with `.tdsx` calculated Date pattern**

Previous: build a `.tflx` Prep flow → publish → schedule daily/weekly → flow recalculates `DATEADD(Day_Offset, TODAY())` at runtime. Required scheduling, could fail, added maintenance burden.

New: publish `.hyper` with stored Date (indexes immediately) → create metrics → overwrite with `.tdsx` containing `Date = DATEADD('day', [Day_Offset], TODAY())`. Self-heals forever with zero maintenance — no flow, no scheduling, no refresh needed.

**How it works:**
- `TODAY()` is an unstable function — Tableau re-evaluates it on every query and never materializes it into the extract
- The calculated `Date` field slides forward by one day automatically, every day, with no intervention
- Metrics survive the overwrite because the LUID is preserved and the field name (`"Date"`) stays the same

### Added

**`tdsx_builder.py`** — new module for self-healing Pulse datasources:
- `publish_hyper_for_indexing(df, date_column, ...)` — Step 1: publish `.hyper` with stored Date
- `convert_to_self_healing(df, date_column, ...)` — Step 2: overwrite with `.tdsx` (call AFTER metrics are created)
- `build_hyper_with_date()` / `build_tdsx()` — lower-level builders

### Important

- **Metrics must be created BETWEEN steps 1 and 2** — after the `.hyper` indexes but before the `.tdsx` overwrite
- `prep_flow_builder.py` is kept as a fallback but is no longer the primary approach
- The "Actions Required" section for Pulse builds no longer needs a "Schedule the flow" step
- Restore point: `git tag pre-tdsx-selfheal` — revert with `git reset --hard pre-tdsx-selfheal` if needed

---

## 2026-07-09 — /update Overhaul + Walkthrough Format Standard + Parallel Research

### Fixed

**/update now guarantees identical code across all users (eliminates merge conflicts)**

Previously, `/update` used `git pull` which could fail with merge conflicts when Claude had made local inline fixes to shared files during a build session. Users would get stuck in a conflicted state or end up with stale/divergent code.

**What changed:**
- Replaced `git pull` with `git reset --hard origin/main` — forces all tracked files to match the repository byte-for-byte
- `config.json` is stash-protected (never overwritten)
- `demos/` folder is gitignored (never touched)
- No confirmation prompt — `/update` always proceeds immediately

**Why this matters:** When a bug is found and fixed during one user's session, the fix gets pushed to git. Previously, other users might not get that exact fix due to merge conflicts or local divergence. Now every `/update` guarantees they're running the same code.

### Added

**Walkthrough .docx format standard (codified in CLAUDE.md)**

All demo walkthroughs now follow a consistent 4-section structure:
1. **Demo Scenario** — About the company + Audience & Story
2. **Metrics Reference** — "What it measures" / "Why it matters" per metric
3. **Concierge Prompts** — Ask / Expected response pairs (live from Pulse Discover API when available)
4. **Business Preferences (SDM)** — Copy-paste text for Concierge configuration

This ensures every demo walkthrough feels like the same polished product regardless of who built it or which use case.

**Parallel company research during /build-demo**

Research agent now launches in the background immediately after learning the company name, while the conversation continues (use case, persona, signal, metrics, advanced mode questions). Eliminates 30-90 seconds of dead wait during the build flow.

**Platform indexing outage documentation**

Added guidance for HTTP 400706 errors from Tableau Cloud's catalog indexing service. This is a platform-side issue (not a code bug) that occasionally affects `prod-useast-b` and other pods. Users now get clear instructions: wait for recovery, then retry via checkpoint.

### How to get this update

**If you already have git set up:**
```
/update
```
That's it. The new `/update` command will hard-reset your tracked files to match the repo.

**If you've never updated before or hit a merge conflict previously:**

Run these commands manually in your terminal (from the AIO Analytics Builder directory):
```bash
git fetch origin main
git reset --hard origin/main
```
This will fix any conflicted state and put you on the latest code. Your `config.json` and `demos/` folder will not be affected.

**After updating:** Start a new Claude Code session so the updated skill files and CLAUDE.md take effect.

---

## 2026-07-06 — Prep Flow Auto-Refresh + Build Workflow Restructure

### Added

**`prep_flow_builder.py` — Automated date refresh via Tableau Prep flows**

Programmatically builds self-contained `.tflx` Prep flows that keep Pulse demo dates fresh automatically. The flow embeds the CSV data with relative day offsets and calculates `Date = DATEADD('day', [Day_Offset], TODAY())` at runtime. When scheduled daily/weekly on Tableau Cloud, demos never go stale.

- `build_prep_flow(df, date_column, datasource_name, ...)` — generates the .tflx
- `publish_and_run_flow(flow_path, flow_name, ...)` — publishes to Tableau Cloud and triggers execution

**Post-build "Actions Required" section**

Every `/build-demo` completion now prints a clear **Actions Required** section listing only the manual steps the user is responsible for (schedule the flow, set goals, paste business preferences). Each action has Where/Do/Why format.

### Changed

**Pulse build order restructured: flow-first approach**

Previous: publish .hyper → create metrics → create flow (afterthought)
New: build Prep flow → run flow (creates published datasource) → create metrics against it

Benefits:
- Datasource is "owned" by the flow from the start
- No separate `.hyper` publish step needed
- No auth mismatch when the flow overwrites on scheduled runs
- Single source of truth: the flow IS the datasource publisher

### Fixed

**Pulse definition ID parsing**

The POST `/api/-/pulse/definitions` response wraps everything under a `"definition"` key:
```
resp["definition"]["metadata"]["id"]      → definition ID
resp["definition"]["metrics"][0]["id"]    → metric ID (no separate GET needed)
```
Previously documented as `resp.get("metadata", {}).get("id")` which returned None.

---

## 2026-06-23 — Fix Pulse Insights API language/locale enum format

### Fixed

**Brief API requires enum-format `language` and `locale` fields**

The Pulse brief endpoint (`POST /api/-/pulse/insights/brief`) requires `"LANGUAGE_EN_US"` and `"LOCALE_EN_US"` — not plain strings like `"en"` or `"en_US"`. Using plain strings causes a silent 400 "Invalid request" with no detail about which field is wrong.

---

## 2026-06-23 — Add /update command

### Added

**`/update` slash command** — Pulls the latest version from git, shows what changed, and summarizes updates in plain language. Other SEs can now run `/update` instead of manually running `git pull`.

---

## 2026-06-23 — Fix allowed_dimensions format + response parsing in Pulse payloads

### Fixed

**Pulse `allowed_dimensions` must be flat strings, not objects**

`extension_options.allowed_dimensions` requires a flat list of field name strings (e.g. `["Region", "Program Type"]`). Using objects like `[{"field": "Region"}]` causes a silent 400 "Invalid request". Updated CLAUDE.md Known Pitfalls and build-demo skill with the correct format.

**Pulse definition creation response parsing**

Definition ID is nested under `metadata.id` in the POST response — not at the top level or under `definition.id`. Incorrect parsing caused `def_id=None`, which broke the `GET /definitions/{def_id}/metrics` call and prevented subscriptions from being created in the same run.

---

## 2026-06-23 — Pulse 2026.2 Payload Fix + Canary Validator

### Fixed

**Pulse metric creation broken after Tableau Cloud 2026.2 release**

Root cause: 2026.2 added stricter payload validation to `POST /api/-/pulse/definitions`. Fields that were previously optional are now required, and aggregation/format combinations are now validated. The generic 400 "Invalid request" error gives no detail about which field is wrong — took 4 days of debugging to isolate.

**New required fields in 2026.2:**
- `extension_options` — must be present (with `allowed_dimensions`, `allowed_granularities`, etc.)
- `insights_options` — must be present (can have empty `settings: []`)
- `comparisons` — must be present (can have empty `comparisons: []`)

**New validation rules:**
- `AGGREGATION_AVERAGE` requires `is_running_total: false` — combining AVERAGE with running total now returns 400
- `NUMBER_FORMAT_TYPE_PERCENTAGE` cannot be used with `AGGREGATION_SUM`
- Sentiment must use SCREAMING_SNAKE format (`SENTIMENT_TYPE_UP_IS_GOOD`, not `SentimentTypeUpIsGood`)
- Subscriptions payload changed to flat format: `{"metric_id": "...", "followers": [{"group_id": "..."}]}`

### Added

**Pulse API Canary Validator** (`pulse_validator.py`)
- Runs against 10ax.online.tableau.com (first pod to receive each release)
- Tests 8 payload variations: AVERAGE/SUM/COUNT aggregations, NUMBER/CURRENCY formats, sentiment types, PATCH, subscriptions
- Integrated into `/build-demo`: runs automatically weekly or when the canary pod's build version changes
- If tests fail, warns the user that a breaking change is incoming before it hits their production site
- Credentials stored in `config.json` (pulse_validation profile), not hardcoded

### Changed
- Updated `CLAUDE.md` Known Pitfalls with 2026.2 payload requirements
- Updated `/build-demo` Phase 3 (Pulse metrics) with correct payload format and code example
- Renamed `/refresh-demo` → `/refresh-dates` (Pulse-only, clarified in all docs)
- Moved Advanced Mode from step 0b to step 4c (after metrics are decided)

---

## 2026-06-23 — Session Summaries + CRMA in About Info

### Added
- **Session summaries** — `/build-demo` now saves a structured session summary after every build (company, decisions, assets, resume instructions). Enables "pick up where you left off" in future conversations.
- **New/resume prompt** — `/build-demo` now asks at the start whether this is a new build or resuming an existing one. If resuming, loads the session summary and skips completed phases.
- **Generic session summaries** — long working conversations (troubleshooting, debugging, multi-step projects) offer to save a summary at the end for future context restore.
- **Updated README + OVERVIEW** — CRMA now listed as the 4th output mode alongside Pulse, Next, and CSV in all project documentation.

---

## 2026-06-19 — Rename /refresh-demo → /refresh-dates

### Changed
- Renamed `/refresh-demo` skill to `/refresh-dates` to clarify its purpose
- Updated description: this is **Pulse-only** — Tableau Next demos use self-healing Display Date formula and never need refreshing
- Simplified the Tableau Next section in the skill (just notes dates are self-healing, no re-ingest offered)
- Updated all references across CLAUDE.md, OVERVIEW.md, README.md, and build-demo.md
- Moved Advanced Mode in `/build-demo` from step 0b (before company name) to step 4c (after metrics are decided) — signal tuning is more meaningful once you know the actual metrics

---

## 2026-06-16 — CRM Analytics (CRMA) Output Mode

### Added

**CRM Analytics as 4th output mode** (`crma_uploader.py`, `crma_dashboard_builder.py`)
- Full dataset upload via InsightsExternalData API (metadata → base64 CSV chunks → process → poll)
- Automatic field schema generation from METRIC_CONFIG and dimension lists
- CRMA dashboard builder: SAQL steps (time series, grouped bars, KPIs), chart widgets, filter dropdowns, text headers
- Brand color integration: background container, text colors, chart themes
- App/folder management: find_or_create_app for organizing assets
- Security predicate helper for row-level security on datasets
- CRMA guidance document integrated into build flow (SAQL pitfalls, PATCH rules, field naming)

---

## 2026-06-10 — Viz Template Library + Validation Engine + Dashboard Builder

### Added

**Visualization template library** (`viz_templates.py`, `viz_builder.py`)
- 9 chart templates: trend_over_time, multi_series_line, bar_by_category, stacked_bar, horizontal_bar, donut, scatter, heatmap, funnel
- Auto-recommends chart types from METRIC_CONFIG based on field names and aggregation patterns
- Builds complete API payloads with correct fields, encodings, style, marks, legends
- Infers number formats (%, $, decimals) from field name patterns
- Supports brand color palettes and style overrides
- Adapted from alaviron/tableau-skills template library (internal Salesforce)

**Pre-POST validation engine** (`viz_validator.py`)
- 17 rules checking all known API failure modes before hitting the endpoint
- Validates: root fields, view structure, visualSpecification keys, marks structure, style (fonts/lines/axis/encodings/headers), encoding field references, donut requirements, size encoding support
- Catches errors locally instead of learning from 400 responses
- Returns actionable fix suggestions for each failure

**Dashboard layout builder** (`dashboard_builder.py`)
- 4 layout patterns: standard (3 metrics + 2x2 vizzes), metrics_heavy (6 metrics + 3 vizzes), story_flow (3 metrics + wide hero + 2-up), wide_viz (3 metrics + 2 full-width)
- Auto-selects pattern based on widget counts
- Produces complete dashboard payload with widgets dict, layouts, containers
- ASCII preview generation for user confirmation before building
- 72-column grid with rowspan 15 metric cards (matches our existing preference)

**Style defaults module** (`style_defaults.py`)
- Font builder (7 required keys), line builder (4 keys), shading, field labels
- Brand color override system
- Number format helpers for axis, encoding, and header fields
- Marks header/panes style builders with all v66.12 required fields

---

## 2026-06-05 — Pulse Refresh Pattern + Dynamic Offset + /refresh-demo Rewrite

### Changed

**Pulse date freshness: refresh-based instead of self-healing**
- `.tdsx` packages NEVER index on Tableau Cloud (confirmed: 14+ hours with no indexing, across multiple tests with both hand-crafted and Cloud-format `.tdsx` files)
- True self-healing via calculated fields is not possible for Pulse on Tableau Cloud
- New pattern: publish `.hyper` → set `use_dynamic_offset: True` via PATCH → run `/refresh-demo` before meetings to regenerate data anchored to today
- Metrics survive `.hyper` datasource overwrites — no deletion/recreation needed on refresh

**`/refresh-demo` rewritten from scratch**
- Old purpose: upgrade legacy demos to `.tdsx` self-healing (no longer applicable)
- New purpose: regenerate data + re-publish `.hyper` to keep Pulse dates fresh
- Supports refreshing a single demo by slug or all demos at once
- ~30 seconds to refresh (data gen + publish)
- Optional Tableau Next re-ingest for demos that also use Data Cloud

### Added

**Pulse 26.2 API findings documented**
- `extension_options` must be set via PATCH (not accepted in POST create payload)
- `temporality: 'TEMPORALITY_UNSPECIFIED'` causes 400 on create — field is read-only
- PATCH Content-Type: `application/vnd.tableau.metricqueryservice.v1.UpdateDefinitionRequest+json`

---

## 2026-06-04 — Pulse .hyper Direct Publish Fix

### Fixed

**Pulse datasource indexing: publish .hyper directly, never .tdsx**
- Publishing `.tdsx` packages causes Pulse to take 2+ hours (or indefinitely) to index the datasource — metric creation fails with 404 "Not Found" during that window
- Publishing `.hyper` directly allows Pulse to index in seconds and metric creation succeeds immediately
- Root cause: Pulse's internal discovery system processes raw `.hyper` files on a fast path but queues `.tdsx` packages for deferred processing
- Updated all Pulse publish calls to use `server.datasources.publish(ds_item, hyper_path, "Overwrite")` instead of `.tdsx`
- Pulse metric `time_dimension` now references raw `Date` column (not calculated `Display Date`)

---

## 2026-06-03 — Viz Field Role Exclusivity + Summary Clarity

### Fixed

**Visualizations: field role exclusivity rule**
- Added a guard to prevent placing the same semantic field in both a grouping slot (dimension/columns) and an aggregation slot (measure/rows) in the same visualization
- This caused charts to silently fail to render — reported by a user whose build needed manual correction
- Rule added to both `build-demo.md` Phase 5 instructions and `CLAUDE.md` Known Pitfalls

### Improved

**Final summary: business preferences callout**
- The post-build summary now explicitly tells the user that Business Preferences are at the end of the walkthrough `.docx` file, includes the full file path, and reminds them where to paste it in the SDM UI

---
## 2026-05-29 — Pulse Goals/Thresholds + HCHSP Demo

### Added

**Pulse goals/thresholds support (data-side + documented manual setup)**
- `METRIC_CONFIG` now supports an optional `goal` dict with `value`, `field`, `name`, `direction`
- Data generation adds constant target columns to the datasource (e.g. `Attendance Target = 0.85`)
- Walkthrough `.docx` includes a "Setting Up Goal Lines" section with field-to-metric mapping table
- Company research step now explicitly calls out finding regulatory thresholds and compliance targets

**Known Pitfall: Pulse `datasource_goals` API is non-functional**
- Tested all payload variations: `basic_specification`, `threshold_basic_specification`, minimal — all return 400 "Invalid request"
- PATCH/PUT on existing definitions also fails
- Workaround: include target columns in datasource + document 2-minute UI setup

**HCHSP (Hidalgo County Head Start Program) demo built**
- 27 campuses across 8 ISDs in Hidalgo County, TX
- Metrics: Attendance Rate (85% federal threshold), Dental Completion, Screening Compliance, Family Referral Rate
- Signal: rural ISDs (Monte Alto, Mercedes, La Joya) declining below federal floor; urban campuses masking the problem
- Full walkthrough `.docx` with federal compliance context (45 CFR citations)

---

## 2026-05-28 — Self-Healing Dates (Tableau Next + Pulse)

### Changed

**Both platforms now use self-healing Display Date formulas — no `/refresh-demo` needed**

The same logic applies to both Tableau Next and Pulse:
```
DATEADD("day", DATEDIFF("day", #<build_date>#, [date_field]), TODAY())
```
Each row's date is shifted forward by the number of days elapsed since the build. `TODAY()` evaluates at query time on both platforms, so the most recent data always appears as "today" automatically.

**Tableau Next**: Self-healing calculated dimension on the SDM. Metrics reference it via `{"calculatedFieldApiName": "Display_Date"}`.

**Pulse**: Self-healing calculated field embedded in a `.tdsx` package (ZIP of `.tds` XML + `.hyper`). Pulse evaluates `TODAY()` fresh on every query because "unstable functions" are excluded from extract materialization.

### Key findings
- SDM calculated dimensions use `#YYYY-MM-DD#` hash-delimited date literals (not `DATE(y,m,d)`)
- Metric `timeDimensionReference` for calc dims must use `calculatedFieldApiName` (not `tableFieldReference`)
- Pulse `.tdsx` calc fields use single quotes: `DATEADD('day', ...)`; SDM uses double quotes
- Tableau Cloud evaluates `TODAY()` at query time for both published extracts and SDM expressions

### Updated files
- `CLAUDE.md` — unified date-shifting rule, new Known Pitfall for `calculatedFieldApiName`
- `.claude/commands/build-demo.md` — Phase 2 documents `.tdsx` packaging; Phase 4 documents self-healing calc dim
- `.claude/commands/refresh-demo.md` — reframed as legacy upgrade tool only
- `OVERVIEW.md` — both platforms documented as self-healing
- `README.md` — Step 5 now says "no action needed"

---

## [Unreleased]

---

## 2026-05-21 — Field Descriptions for AI Optimization

### Added

**Automatic field descriptions on every SDM measurement and dimension**
- `METRIC_CONFIG` entries now carry a `description` field; it is included in the measurement PUT payload (same call as `aggregationType` — no extra round-trip)
- A `DIM_DESCRIPTIONS` dict at the top of each demo script maps dimension field names to plain-language descriptions written for Concierge to read ("Use this field to..." style)
- After DO creation, a loop PUTs descriptions on every filterable dimension via `PUT /services/data/v65.0/ssot/semantic/models/{sdm}/data-objects/{do}/dimensions/{api}`
- Descriptions are generated during the company research phase so they reflect the actual use case and terminology

These descriptions appear in the Tableau Next UI and are the primary signal the Analytics AI Agent uses to understand what each field means. Without them, Concierge cannot accurately answer questions about the data.

---

## 2026-05-21 — Conversational Analytics Principle + TriNet Dimension Expansion

### Added

**Conversational analytics design principle**
- Added a core design principle to both `build-demo.md` and `CLAUDE.md`: every demo must let the audience answer four questions — What is wrong? Where is it worst? Why is it happening? Who is most at risk?
- Dimensions must be designed to support each layer of that conversation, not just produce a chart
- Signal amplification by segment (high-cost plans hit harder, micro clients harder than mid-market, specific regions lead) so filtering feels like discovery, not decoration

**TriNet demo — drillable dimensions**
- Added `plan_cost_tier` (Low/Mid/High) and `workforce_type` (Technical/Administrative/Sales/Mixed) to client generation — with realistic distributions by vertical (Tech/Life Sciences skew High cost; Nonprofits skew Low)
- Added three benefit category metrics: `medical_enrollment_rate`, `dental_enrollment_rate`, `voluntary_plan_enrollment_rate` — with differentiated signal decay (voluntary drops at 1.8× the primary signal, medical at 0.2×) to show cost-sensitive benefits drop first
- All new dimensions denormalized into the fact table so the SDM can filter by them (IngestAPI DLO join workaround)
- Signal now amplified by segment: High-cost tier × 1.5, Micro size × 1.3, Northeast/West regions × 1.2–1.3 — creating a real investigative story
- Dashboard expanded to 3 rows of vizzes (6 total): overall trend, voluntary opt-in, voluntary plan breakdown, medical trend, utilization, satisfaction
- Metric tiles updated to show Benefits Enrollment Rate, Voluntary Opt-in Rate, Voluntary Plan Rate as the three opening KPIs
- `additionalDimensions` on metrics now includes vertical, size_band, region, state, plan_cost_tier, workforce_type

---

## 2026-05-21 — Update Check on Skill Launch

### Added

**Automatic update check in `/build-demo` and `/setup`**
- Both skills now run `git fetch origin main` at startup and compare the remote commit count to the local HEAD
- If the remote is ahead, the user is prompted to pull before continuing, with a summary of what changed (`git log --oneline`)
- If the user declines, the build or setup proceeds with their current version
- Failures (no network, not a git repo) are silently ignored

---

## 2026-05-21 — Autonomous Mode Persisted + TriNet Build Fixes

### Changed

**Autonomous mode is now always on**
- The `allow` block in `.claude/settings.local.json` is no longer removed after each build — autonomous mode persists across sessions
- `/build-demo` no longer asks "would you like to run autonomously?" at the start of each session
- Instead, it notifies the user at build start that autonomous mode is active and explains how to switch to manual mode by typing "manual mode"

### Fixed

**Bulk ingest: daily-grain fact tables were losing all but the last day**
- Root cause: fact stream was created with `client_id` as the sole primary key; `upsert` with a non-unique PK overwrites previous rows, leaving only the final day's data
- Fix: added a `record_id` surrogate key (`date_clientid`, e.g. `2025-05-21_TN-10051`) as the stream PK so each client×day row is unique
- Note: the Bulk Ingest API only supports `upsert` and `delete` — `insert` returns 400

**Rate metrics displayed as decimals instead of percentages**
- CLCs for rate metrics (stored as decimals 0–1) now multiply by 100: `AVG([DO].[field]) * 100`
- Viz format suffix and axis format updated to `%` with 1 decimal place for rate fields
- Non-rate metrics (e.g. satisfaction scores) use a separate format with no suffix
- `METRIC_CONFIG` entries now carry an `is_rate` flag to control CLC expression and viz formatting

**Dashboard container widgets missing from widgets dict**
- Container widgets referenced in the layout's `page_widgets` were not included in the top-level `widgets` dict, causing 500 "Cannot invoke EntityObject.getId()"
- Fix: every widget name in the layout must have a corresponding entry in `widgets` with `type`, `name`, `actions: []`, and `parameters`

**Schema registration always updates existing schemas**
- Phase 1 previously skipped schema registration if the schema name already existed on the connector
- Fix: always PUT the current `FACT_FIELDS`/`DIM_FIELDS` definitions, replacing stale schemas — ensures new fields (e.g. `record_id`) are picked up without manual cleanup

### Added (CLAUDE.md pitfalls)

- Bulk Ingest: only `upsert` and `delete` are valid operations; `insert` returns 400
- Bulk Ingest: daily-grain fact tables need a surrogate `record_id` PK (`date_clientid`)
- Schema registration: PUT always replaces — don't skip if schema already exists when fields have changed
- Dashboard: all widget names in the layout must have entries in the `widgets` dict, including containers
- Dashboard widget entries need `actions: []`, `name`, `type`, `source`, and `parameters`

---

## 2026-05-14 — Retry Cleanup Extended to Workspace + SDM

### Fixed

**Stale SDMs and workspaces from failed runs**
- Extended the retry cleanup pattern (previously applied only to vizzes/dashboards in phase 6) to the workspace and SDM creation phase (phase 4)
- `all_ws_apis` and `all_sdm_apis` are now tracked in the checkpoint alongside `all_viz_apis` and `all_dash_apis`
- At the start of each phase 4 run, all previously created workspaces and SDMs in those lists are deleted before new ones are created, preventing accumulation of stale assets across retries
- Derived checkpoint keys (`ws_api`, `sdm_api`, `do_api`) are cleared before recreation so the phase always starts clean

---

## 2026-05-14 — Business Preferences, Brand Colors, Retry Cleanup, Advanced Mode

### Added

**Business Preferences for Tableau Next SDMs**
- The build now generates SDM-level Business Preferences text tailored to the company and use case — structured as `#`-prefixed instruction lines covering entity context, leading vs. lagging indicators, diagnostic dimensions, terminology, and time comparison defaults
- Text is saved to the checkpoint, included as a dedicated "Business Preferences (SDM)" section in the concierge walkthrough `.docx`, and printed in the final summary with a clear callout to paste it into the SDM manually
- Note: there is no public REST API for this field — it must be set in the UI (Data 360 → Semantic Model → [SDM] → AI Optimization → Manage Business Preferences)

**Brand Colors for Tableau Next dashboards**
- `/build-demo` now asks whether to use brand colors when building a Tableau Next demo for a real company
- If yes, Claude researches the company's brand guidelines and applies a `BRAND` dict (primary, secondary, chart_bg, text, dash_bg) to dashboard background/gutter and visualization shading/fonts
- Dark primary colors are automatically tinted: each channel blended 90% toward 255 (e.g. `#033C5A` → `#E6F1F6`)
- If no, or for fictitious companies, defaults to `#F3F3F3` background and `#2E2E2E` text

**Advanced Mode for `/build-demo`**
- Optional mode unlocked at the start of each session — never saved to config
- Configures four parameters per build:
  - **History length** — 6 / 12 / 24 (default) / 36 months
  - **Time grain** — daily / weekly / monthly (default); warns on daily + 36 months combination
  - **Signal design** (per primary metric) — severity (15% / 25% / 40% / custom), onset (−3 / −6 / −9 months), and shape (ramp / accelerating / step)
  - **Supporting metric strength** — subtle (8%) / moderate (12% default) / strong (18%)

**Cross-org OAuth error handling in `/setup`**
- Added two new troubleshooting blocks to the Salesforce OAuth browser flow step:
  - `invalid_client_id`: app not yet activated — wait 2–10 minutes and retry
  - `Cross-org OAuth flows are not supported`: browser is logged into the wrong org — sign out of all Salesforce sessions, log back into the target org, then retry

### Fixed

**Retry cleanup for Tableau Next phase 6**
- Vizzes and dashboards created during failed phase 6 runs are now tracked in `cp["all_viz_apis"]` and `cp["all_dash_apis"]` in the checkpoint
- At the start of each phase 6 run, all previously created assets in those lists are deleted before new ones are created
- These lists are never cleared on phase reset — they survive across retries so stale assets from any prior run are always cleaned up
- Safety rule: Claude will only delete assets that appear in those checkpoint lists; any other deletion requires explicit user confirmation

**VizQL visualization format**
- Rewrote `make_viz` to use the correct VizQL format: `layout: "Vizql"`, columns/rows as field-key arrays, all required top-level and style keys present
- Fixed series of 400 errors from missing required fields: `encodings`, `headers` (style + marks), `legends`, `lines`, `marks.panes`
- `style.marks.headers` now uses the `_marks_headers_style()` pattern
- `marks.panes` is a direct object specifying the chart type, not nested under `default`
- `style.lines` uses explicit keys — `{"referenceLines": {}}` is invalid
- `legends` is required at the top level of `visualSpecification`; use `{}` when no color dimension

**DLO status polling**
- Fixed status field path: `body.get("dataLakeObjectInfo", {}).get("status") or body.get("status", "UNKNOWN")` — the top-level `status` field is not always present
- Added 30-second post-ACTIVE wait before submitting bulk ingest jobs to allow schema propagation

---

## 2026-05-12 — Initial Release

### Added

- **`/setup`** — guided one-time configuration wizard for Tableau Cloud (PAT) and Salesforce (OAuth + Data Cloud); discovers or creates an Ingest API connector; supports multiple named profiles in `config.json`
- **`/build-demo`** — story-driven demo builder with three output modes:
  - **Tableau Pulse** — publishes `.hyper` datasource, creates Pulse metric definitions with correct granularities, creates a group, and subscribes it to all metrics
  - **Tableau Next** — pushes data to Data Cloud via Bulk Ingest API, builds a Semantic Data Model with relationships, calculated measurements, and metrics, then creates visualizations and a dashboard
  - **CSV export** — exports the generated dataset for use in any viz tool
- **Synthetic data generation** — 24 months of history, one row per entity per month, with an engineered signal ramp over the last 6 months
- **Concierge walkthrough `.docx`** — generated automatically with ordered Concierge prompts and talking points for each demo
- **Checkpoint/resume** — each build writes a `{slug}_checkpoint.json` after each phase so interrupted runs can resume without re-ingesting data or re-creating assets
- **`connections.py`** — centralized auth module; all demo scripts import from here, never inline credentials
- **`config.json.template`** — safe-to-commit template showing required credential fields
