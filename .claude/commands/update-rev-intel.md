---
description: Tailor a demo org's Revenue Intelligence data to a customer
allowed-tools: Bash(python3 -m revintel demos/* roll*), Bash(python3 -m revintel demos/* add*), Bash(python3 -m revintel demos/* refresh*), Bash(python3 -m revintel demos/* account360*), Bash(python3 -m revintel demos/* opty360*), Bash(python3 -m revintel demos/* touches*), Bash(python3 -m revintel demos/* cases*), Bash(python3 -m revintel demos/* ed-dataset*), Bash(python3 -m revintel demos/* ed-fields*), Bash(python3 -m revintel demos/* inspector-fix*), Bash(python3 -m revintel demos/* walkthrough*), Bash(python3 -m revintel demos/* screenshots*)
---

# /update-rev-intel — Tailor a demo org's Revenue Intelligence data to a customer

Re-skins a shared demo org's CRM data so **Revenue Intelligence** (Revenue Insights + Einstein Account Management) tells a story built for one customer and use case: their products, segments, team, renewal motion and the problem they want to solve. It then refreshes CRM Analytics in the right order and verifies the dashboards' data.

It changes **real CRM records** in the org: accounts in a shared demo pool, opportunities, line items, contacts, activities, users, roles, territories and quotas. Everything it loads carries a demo external ID, every destructive step writes a CSV backup first, and loads are insert-only, so re-runs never duplicate.

All logic lives in the `revintel/` package and `crma_refresh.py`. This command only orchestrates. Customer specifics live in `demos/{slug}/config.py` (template: `revintel/config_template.py`; worked example: `demos/knowbe4_renewals/kb4_config.py`). The web UI calls the same CLI.

```
python3 -m revintel demos/{slug} inspect | plan | apply | team <people|reassign|quotas> | touches | refresh | reset
python3 -m revintel demos/{slug} roll | add | cases | account360 | opty360 | ed-dataset | walkthrough | screenshots
```

## Usage

- `/update-rev-intel {slug}`: full flow (inspect → design → plan → apply → refresh → verify)
- `/update-rev-intel {slug} --refresh`: Data Sync + recipes only
- `/update-rev-intel {slug} --dates`: date refresh (reset, then apply anchored to today)
- `/update-rev-intel {slug} --inspect`: read-only org survey
- `/update-rev-intel {slug} --account360`: build or update the Account 360 dashboard for the Account record page (step 9)
- `/update-rev-intel {slug} --opty360`: build or update the Opportunity 360 dashboard for the Opportunity record page (step 9)
- `/update-rev-intel {slug} --touches`: re-apply the featured deal's touches and support cases (step 4, 3), then `--refresh`
- `/update-rev-intel {slug} --ed-dataset`: write the Einstein Discovery win-likelihood data, load it, create the Opportunity fields (step 10)
- `/update-rev-intel {slug} --inspector-fix`: name the Inspector's days-since column (step 11)

No slug: list `demos/` folders that have a revintel config and ask which, or offer a new one.

**Started from the web UI?** The **Update Rev Intel Data** page (home page → Tools & Skills) captures the answers to step 2 in `demos/{slug}/rev_intel_request.json`: customer, use case, requirements, org, products (core / dropped at renewal / new), story (problems, where it's worst, counter-trend, root cause, leading indicator), team (leader, people under the leader, regions, segments, personas, split-role), forecast window. It also writes a minimal `config.json` (org only). The whole flow can run in the UI: **Draft with Claude** (`python3 -m revintel demos/{slug} draft`) writes `config.json` and `pool_seed.json` from the answers plus `out/inspect.json`, validates them by running `plan`, and records assumptions and questions in `out/draft_notes.json`. **Revise draft** (`draft --feedback "…"`) applies the SE's changes. **Build everything** runs `team people` → `apply` → `team reassign` → `team quotas` → `touches --apply` → `refresh`. The page also shows the EAM Reconfigure answers. If the SE comes to Claude Code instead, read `rev_intel_request.json` (and `draft_notes.json` if present) first, treat the answers as given, and only ask about gaps. `draft` refuses folders with a hand-written Python config.

## Ground rules

- **Align everything to the customer and use case.** Research the company (products, pricing model, segments, regions, go-to-market), and read any requirements doc the SE shares (a BRD, RFP or discovery notes). Every product, segment, stage, field and story beat should trace back to that research or doc. Ask when the research doesn't say.
- **Never upload CSVs over CRM Analytics datasets.** Edit CRM records and run the recipes (CLAUDE.md Known Pitfalls).
- **Only delete what the build created or the user approved.** One-off cleanup of another tool's leftovers is an explicit, backed-up step that the user confirms. Records owned by shared personas belong to other demos.
- Use `AskUserQuestion` buttons at each decision. Show the plan's story stats before any org write.

## Steps

### 1. Connect and inspect (read-only)
1. Find the org: `sf org list`. The sf CLI alias goes in `ORG_ALIAS`. AIO `config.json` profiles may point at a different org, so check the instance URL.
2. Create `demos/{slug}/` with a minimal `config.py` (just `ORG_ALIAS`), then run `inspect`. Read `out/inspect.json` and resolve every warning with the user:
   - **Duplicate template apps** (e.g. two "Customer Insights 2"): find which one the dashboards read; offer to remove the other.
   - **EAM filters**: note the current Opportunity/Account record-type answers; they'll need **Reconfigure** in step 6.
   - **Two "Standard Price Book"s**: use the `IsStandard` Id.
   - **Scheduled Apex**: read each job's class body. Demo-refresh jobs (e.g. `SalesInsightsRefresh`) create, close and re-date opportunities and write quotas. Patch them to skip `Demo_External_ID__c` records and pool accounts, or pause them, with the user's OK. Keep the original class in `demos/{slug}/apex/orig/`.
   - **Shared personas**: if the team users own other demos' opportunities, plan `team reassign`.
3. Look for leftovers from earlier tools (MeshMesh, CSV loads): stray line items, re-labelled products, duplicate renewals. Back up, then clean only with the user's approval.

### 2. Design the story with the user
**Default: keep the team already built in the org and swap only the data.** If another demo folder has been loaded in the same org (its `out/checkpoint.json` lists `opportunities` done and its config names the same `ORG_ALIAS`), copy its team unchanged: leader, users (including its `new_users.json` people), managers, leads, lead roles (reuse the developer names; renaming a role to fit the customer is fine), sub-roles, split-role person, territories, territory users, quota settings and pool accounts. Keep every segment's key, owner and territory, so each person keeps their seat and the click path stays the same. Change only what the segments mean, the accounts, products, deals and the story multipliers. One org holds one customer at a time with a shared team: before `apply`, run `reset` on the previous demo's folder so its deals don't mix into Revenue Insights (ask first). Design a new team (`team_mode: "new"` in the Web UI) only when the customer needs a different forecasting structure, as KnowBe4 did. Draft with Claude follows the same rule (`revintel/draft.py` `TEAM_REUSE`).

Write it into `config.py`. Present each block and confirm it:
- **Products:** catalog, list prices and price book entries (create Product2 + PBEs if missing). Set `CORE_PRODUCT`, a `CHURN_PRODUCT` if the story has product churn, `LAUNCHED_PRODUCTS`, attach rates by size and expansion weights. Whitespace should read as "most own the core, fewer own the add-ons".
- **Segments:** region × size teams with owners and territories. Follow the CLAUDE.md signal rules: one or two culprit segments (`mult` 1.5–2.5), moderate segments (~1), flat (~0.3), one counter-trend (-0.05…-0.15). Add a leading indicator (the `drop` signal precedes `churn`) and loss-reason mixes from the org's dependent picklist (save it to `loss_reasons.json`).
- **Team:** aim for **7–9 people directly under the sales leader** in Revenue Insights. `LEAD_ROLES` puts each lead in a child role of `SALES_LEADER_ROLE` as forecast manager; add `SUB_ROLES` for one drill level. Use existing SDO personas, or fictional `NEW_USERS` (never real customer employees' names). Hybrid leads get `OWNER_SPLITS`. If the use case has one, include a split-role example (HR line outside the team, forecast line through a territory).
- **Territories:** mirror the customer's forecast structure. Every open renewal needs a territory with a forecast manager and an unbroken chain to the top (no orphans).
- **Forecast-window asks** from the AE (e.g. "renewals for Cindy and Ely closing Nov–Jan, various stages, ATR ≠ Amount"): set them in `FOCUS`.
- **Pool:** reuse tagged `AIO-POOL` accounts, or pick unused accounts (no opportunities, contacts, cases, orders or assets) and write `pool_seed.json` with re-skinned names for the customer's regions.

### 3. Plan (local)
`python3 -m revintel demos/{slug} plan`. Check the story stats with the user: churn by segment by half-year (culprit rising, counter-trend flat), open renewals by stage, co-terms, products dropped, whitespace, win rate. Tune `config.py` and re-plan until it reads right. Nothing touches the org yet.

### 4. People, then data
1. `team people`: creates new users and lead roles (before the data, so owners exist).
2. `apply`: sales process (optional), external-ID field, managers, territories, pool accounts and record type, contacts, opportunities, line items, activities, owners. Checkpointed; a failed step can be re-run safely.
3. `team reassign` (if needed), then `team quotas`.
4. `touches --apply`: makes the walkthrough's **featured deal** findable from every starting point (details below), and seeds support cases. Needs the walkthrough to have picked a featured account (`out/featured.json`; `touches` builds the walkthrough first if it's missing). Re-run it after `add` or `apply`; `roll --apply` runs it at its end. Set `FEATURED` in the demo config to tune it (`overdue_days`, `clear_next_step`, `cases`, `task_subject`, `enabled`).

**Why the featured deal needs touches.** The talk track starts at the rep's Command Center and has to *find* the deal, not be told it. What each screen counts decides what the data must hold:
- **Sales Rep Command Center → Overdue Activities** counts open tasks on the opportunity overdue for more than 12 days. The renewal needs one (`touches` creates it, due `overdue_days` ago). `touches` also logs a call as an **Event** `last_touch_days` (default 31) ago: `Opportunity.LastActivityDate` counts only closed activity, so without it the deal has no last activity and the win-likelihood model's "Days Since Last Activity" is blank. It is dated beyond three weeks back because Activity2 flags any past-dated activity from the last ~22-28 days as overdue (a completed Task, even an Event), so a more recent call would make the Inspector's Overdue Activities read 2.
- **Account Management → Inspector → Overdue Activities** counts overdue activities *by contact*: a task with no contact is dropped. The task carries a contact of the account (the one its other activities already name). Its Escalated Cases counts the **IsEscalated checkbox**, not Status (`cases` sets it).
- **Revenue Insights → Opportunities Needing My Attention**: *No Activity* lists open deals with nothing logged on the opportunity itself, so the overdue task keeps the featured deal off that tab by design. *No Next Step* lists deals with a blank Next Step: `touches` clears it on the featured deal, which makes it the one the leader finds. The lists fill for the **current month** (last month shows nothing). *Stuck in Stage* needs stage history, which the demo doesn't have.
- **`roll` rewrites Next Steps** when it moves a close date, which is why the touches run at the end of every roll.

If Claude Code's auto mode blocks a write, ask the user to add an allow rule such as `Bash(python3 -m revintel:*)`, one rule per entry. Never try to work around a block.

### 5. App configuration (user, in the UI)
- **EAM Reconfigure:** Analytics Studio → Einstein Account Management → Reconfigure. Opportunity record types must include the renewal record type. Account record type = `POOL_RECORD_TYPE` only, so the page lists just the customer's accounts. Keep every other answer (products = Yes; if asked for the supporting Customer Insights app, pick the one the dashboards read). Back up the EAM recipe first, then diff it after the rebuild.

### 6. Refresh
`python3 -m revintel demos/{slug} refresh`. Data Sync, then the recipe chain in dependency waves (about 45–60 minutes). If the user needs to close the laptop, queue the remaining recipes in Salesforce in dependency order (the org runs one recipe at a time).

### 7. Verify
- `EAM_OpptyProduct` / `Product2` datasets show the customer's product families; `AD_Accounts` has Pipeline / Win Rate / YTD for the pool.
- Revenue Insights quota dataset: the leader's quota = the sum of the leads; each lead appears under the leader (`inspect` → "people under leader"); previous-month attainment is believable (no blank rows, no 1,000%+).
- Ask the user to open the dashboards (Claude can't render them).

### 8. Walkthrough and pictures
`python3 -m revintel demos/{slug} walkthrough` writes `{slug}_demo_walkthrough.html`: the talk track for this build, with its people, deals and numbers. It reads the org's *current* deals (stage, owner, amount, close date, next step, deals added by `add`), so it stays right after a roll. Part One is the rep (Command Center: where I stand, what it takes, which deal needs me [Overdue Activities], act on it [Opportunity 360 on the record], then Account Management: Where to Sell and how the account compares with its cluster, the Inspector, Whitespace → Cluster Analysis, then Account 360 on the record page); Part Two is the leader (Revenue Insights: pacing, what to focus on [No Next Step, current month], Best Case deals, Commit Calculator [Step 2: Select Deal Category = Best Case, since "All" also lists other demos' unpriced deals]). `python3 -m revintel demos/{slug} screenshots [--only 3,4b]` captures each step (needs Playwright; logs in as the rep and leader, and walks each step's clicks) and embeds the pictures. Re-run `walkthrough` and `screenshots` after every `refresh`.

Then write a short "what was generated" note for the AE: renewal counts per owner and territory, close-date months, stages, ATR vs Amount, product details, supporting history and the team hierarchy. Offer to save a session summary.

### 9. Account 360 on the Account page (optional)
`python3 -m revintel demos/{slug} account360 --plan` runs every panel's query for one account and writes nothing; without `--plan` it creates or updates the **Account 360** CRM Analytics dashboard (in AIO's own **AIO Account Insights** app; PATCHed in place on reruns) and rebuilds the walkthrough. It's a near-exact copy of the Sales 360 SDO "Account Embedded" dashboard (`revintel/assets/account360_layout.json`): Revenue, Open Pipeline and Engagement Score cards, each with two link tabs, on the org's real AD_Accounts / Opportunity2 / OpptyProduct2 / Activity2 / Case1 data. No dataset, recipe or Data Sync changes. The preview account defaults to the walkthrough's featured account (`--account "Name"` overrides). The web UI's **Deploy Account 360** button (step 8) runs the same command.

Placing it on the record page is the SE's call (it changes a page others see): Lightning App Builder → **CRM Analytics Dashboard** component → dashboard **Account 360**, height about 360 px, title off, filter `{"datasets":{"AD_Accounts":[{"fields":["Id"],"filter":{"operator":"matches","values":["$Id"]}}]}}`. The walkthrough's step 5 logs in as the rep: share the AIO Account Insights app with the rep and leader (view), and make sure the rep's app and profile get that Account page (ask before assigning a page).

### 9b. Opportunity 360 on the Opportunity page (optional)
`python3 -m revintel demos/{slug} opty360 --plan` runs every panel's query and writes nothing; without `--plan` it creates or updates the **Opportunity 360** dashboard (same AIO Account Insights app). It's a near-copy of the SDO "Opportunity Embedded" dashboard (`revintel/assets/opty360_layout.json`): Revenue Trend & Forecast with Actual vs Prior Year, Opportunity Pipeline with Top Product Whitespace, Support Cases with the account's engagement score, and Engagement (win rate, recent activity, activities, days since the last touch), about the opportunity's *account*, sharing Account 360's queries. Place it on the Opportunity page: **CRM Analytics Dashboard** component → **Opportunity 360**, height about 360 px, title off, filter `{"datasets":{"AD_Accounts":[{"fields":["Id"],"filter":{"operator":"matches","values":["$AccountId"]}}]}}` (the filter is on the *account*: filtering the opportunity dataset would hide the account's other deals). Record pages are assigned per app and profile: a rep who opens the opportunity in another app (e.g. Q Branch, the SDO-Sales default) won't see the panel until that app has the page. Ask before assigning a page; the screenshots open the Sales app for this reason.

### 10. Einstein Discovery data (optional)
`python3 -m revintel demos/{slug} ed-dataset [--rows N] [--seed N] [--check]` writes `out/ed/`: a training file of closed opportunities (`Is Won` is the outcome), a file of the org's open opportunities with story-consistent values, and `data_dictionary.md` (each column's Opportunity field, the new fields, the columns to leave out because they leak the outcome). The outcome follows a known pattern, so the model recovers the story (a named competitor, worst when the compete team isn't engaged; quote status; decision-maker meeting; account win history), and `--check` prints a held-out AUC. Generating reads the org and writes nothing to it.
- `ed-dataset --load` (the web UI's **Load into CRM Analytics**) creates one dataset, `Opportunity_Win_Training`, in AIO's own app (AIO Account Insights). It's one flat table, so no recipe join is needed: Analytics Studio → Create → Story, outcome `Is_Won` (maximize), leaving out the columns the dictionary marks. It touches no dataset the Rev Intel apps read. (An earlier version also loaded the open deals as a dataset; `--load` removes that. A deployed model scores the org's own records, so it isn't needed.)
- `ed-fields [--apply]` (**Create Opportunity fields**) creates the Opportunity fields the model needs and its record-page panel reads: Compete_Team_Engaged__c, Quote_Status__c, Decision_Maker_Met__c, Timeline_Confirmed__c, Account_Wins_Past_Year__c, Activities_Last_30_Days__c, Days_Since_Last_Activity__c (a formula), plus four values on the existing Competitor picklist. New fields have no field-level security for anyone: access goes through the `AIO_Demo_Field_Access` permission set, assigned to the running user and the walkthrough's rep and leader. - `ed-fields --values [--apply]` (**Fill the fields on open deals**) writes the model's inputs on every open demo deal, story-consistent (the featured renewal: Dopple Ganger, compete team not engaged, expired quote, no decision-maker meeting), plus the existing SDO fields the model reads (Competitor, Contract Terms, Discount %, Lead Source, Exec Meeting, Interactive Demo, Project Budgeted, ROI Analysis). A deployed model lists any blank input under "Data Alerts" on the record page. Two of the inputs are stored counts that go stale (Activities Last 30 Days, Account Wins Past Year; a formula can't count related records; Days Since Last Activity is a formula and ages by itself): `ed-fields --refresh-counts --apply` (**Refresh model inputs**) recalculates them from the org's real tasks, events and closed deals, and `roll --apply` runs it, so roll before a demo.

### 11. The Inspector's Days Since Last Activity (optional fix)
The packaged EAM Inspector reads "–" for Days Since Last Activity on every account: its `Activity_Details_1` step leaves the days-since column unnamed (Analytics names it `C`), while the number widget asks for `DaysSinceLastActivity`. `python3 -m revintel demos/{slug} inspector-fix [--apply]` retrieves the shared Inspector components (the package ships copies: `Account_Inspector`, `Account_Inspector_Leads`, which the Account Health & Upside Signals page uses, and `Account_Inspector_with_Predictions`), names the column in each that has the bug (and averages it: the value repeats on each of an account's activities, so a sum would read 504 days), saves the original to `out/backups/` and deploys it. It changes a component every dashboard that embeds it uses, so show the dry run and ask first.

### 12. Agentic demo: Tableau Next Concierge on the team's data (optional)
`python3 -m revintel demos/{slug} agent-model [--apply]` loads the demo team's Revenue Intelligence data into the org's **Revenue Intelligence** semantic model (workspace of the same name), for Concierge. There is **one model per org, shared by every Rev Intel demo**: each `--apply` loads the current demo's data, deletes the rows that aren't this demo's, and pushes this demo's business preferences, so the model is always the customer being demoed.
- **The tables:** seven, one Ingest API stream each (`aio_ri_{table}_{hash}`): Deals, Deal Products (with the products dropped at a won renewal), Support Cases, Activities, Quota Attainment, Account Health (EAM's engagement, health, cluster and peer averages from `AD_Accounts`) and Account Whitespace.
- **Found by name:** the model, workspace and streams are looked up in the org, so another demo or SE reuses them. A model on older columns is deleted and rebuilt under the same label.
- **Refreshes:** `roll --apply` and `refresh` reload it and re-ask the questions when the demo has one.
- **Dry run and reset:** the dry run (the default) shows the row counts and the featured account. `--reset` deletes the shared model and streams for every demo, so ask first.
- **Needs:** the AIO connection's Tableau Next MCP authorized (Web UI → Setup). For an analytics agent built in Agentforce Studio, the org also needs Data Cloud Setup → Feature Manager → **Data Q&A Indexing and Semantic Enrichments** enabled (UI only): without it the agent answers error 11002 "not currently indexed". Concierge and the older Analytics and Visualization agent work without it.
- **Agent access:** a new agent from Agentforce Studio shows in the Agentforce panel only for users with access to it: Setup → Permission Sets → **Access Analytics Agent** → Agent Access → add the agent.

`agent [--sdm API] [--only 1,4] [--list]` asks the talk track's questions to Concierge: where churn is worst, the dropped product, the featured deal and its signals, peers and whitespace, the counter-trend, the forecast. It checks each answer for the names the story expects and flags refusals, then saves `out/agent_{sdm}.json`. It's read-only. `walkthrough` puts the questions and answers in a **Tableau Next Concierge prompts** section (Ask / Expected response). `--sdm ExtendedSalesInsights` compares with the org's Sales Insights model.

Why not the Sales Insights model or Metadata Bridge: Sales Insights reads the whole org (other demos' reps top the rankings), Data Cloud stores a blank Next Step as `''`, and the CRM stream has no custom fields. CRM Analytics Metadata Bridge (Setup, UI only) rebuilds a model from the recipes' source objects and drops what EAM is made of (aggregates, multi-value fields, SAQL).

### Permissions
Claude Code's auto mode blocks commands that write to a shared org unless a permission rule allows them. This command's header pre-approves `roll`, `add`, `refresh`, `account360`, `opty360`, `touches`, `cases`, `ed-dataset`, `walkthrough` and `screenshots` (any demo folder) while it runs, so the skill's own "show the dry run, then ask" step is the gate. `reset`, `apply` and `team` are not pre-approved; if one is blocked, ask the user to approve it or to add a rule to `.claude/settings.local.json` (Bash allow rules, one entry per command). The web UI isn't affected: its server runs the same commands itself.

### Keeping dates fresh: `roll` (default) and `--dates` (full re-anchor)
**`roll`** is the normal way to keep a built demo looking alive. `python3 -m revintel demos/{slug} roll` previews (dry run); `roll --apply` writes; add `--refresh` to chain the CRM Analytics refresh. It plays the days since the last roll through the open deals with small edits: deals reach their close date and close or slip, stages advance, deals turn at risk or recover, amounts and close dates drift, and activity is logged against the opportunities. The bias follows the story (culprit segments slip and drop the churn product more, counter-trend segments less). Only edits create the OpportunityHistory that Revenue Insights' "last 7 days" tiles and Changes tabs read, which a fresh load can't produce. Run it before a demo, then `refresh`. **Rolling ahead to a demo date:** `roll --date 2026-12-10 --allow-future --apply --refresh` plays the days up to the demo the day before it. Deals due by then close now with their future close dates and activities are dated up to the demo, so until then the numbers run ahead of the calendar. The dry run lists what lands after today. Run it at most a day or two ahead: the "last 7 days" tiles read when the edits were made. **Closing deals on demand** (for a recording, when the month looks flat): `roll --apply --close today=3,2026-11-03=1,2026-11-04=1 --keep "Amstel,Rheinland" --max-deal 800000`. `--close` closes that many Commit / Best Case deals on each date (back-dating is fine; the Closed Won line reads CloseDate), weighting Commit, higher Einstein scores, healthier segments and smaller deals. `--keep` freezes deals whose name contains any of the listed words (protect the deals your click path uses), `--max-deal` raises the size cap (default 400000, so the headline deals stay open), and `--close-only` skips the day simulation so it can be repeated the same day without double-drifting amounts. Preview first, then run `refresh`.

**`add`** is the companion: `python3 -m revintel demos/{slug} add [--apply] [--count N]` creates new expansion deals on existing accounts for products they don't own, so the New tab fills and pipeline coverage moves (counter-trend segments get more). Run `roll`, then `add`, then `touches --apply` (the roll already ran it, `add` doesn't), then `refresh`. Always show the dry-run summary first and ask before `--apply`.

**`--dates`** (a full re-anchor): `reset` (deletes the pool's demo opportunities, contacts and activities), then `apply --today`, `team quotas` and `refresh`. Use only when the story itself needs re-dating (for example the forecast window has been used up): it throws the history away, so Revenue Insights shows one big jump and then goes flat.
