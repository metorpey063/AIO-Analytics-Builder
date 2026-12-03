# /deploy-service-insights — Deploy Service Insights to any org with Data Cloud

Deploys a standalone copy of Tableau Next **Service Insights**: the three original dashboards (Cases, Omni-Channel, My Service Performance), their 46 vizzes, and the semantic model behind them (95 calcs, 8 parameters, 29 metrics, 19 joins), backed by CSV data in 14 Ingest API streams. The org needs Data Cloud and an AIO profile. It doesn't need Service Cloud, Omni-Channel, surveys or any CRM data.

The data is a snapshot of the story `/seed-service-insights` loaded into the Tableau Next & Slack org, so the quick deploy shows the same numbers as the real one. At deploy time every date moves forward by the whole weeks since the snapshot, and the presenter's rows become the deploying user's: My Service Performance filters on the viewer, so whoever deploys sees their own numbers.

All logic lives in `serviceinsights/` (`deploy.py`, which runs the Sales Insights engine in `salesinsights/deploy.py` with Service Insights' package). This command only orchestrates.

```
python3 -m serviceinsights check  --profile <key>   # read-only preflight: auth, ingest connector, source-org guard
python3 -m serviceinsights deploy --profile <key>   # checkpointed; rerun resumes where it stopped
python3 -m serviceinsights status --profile <key>   # what's deployed, what failed
python3 -m serviceinsights reset  --profile <key>   # delete only what the deploy created
```

## Steps

1. **Pick the org.** Show the Salesforce profiles from `config.json` with their instance URLs, using `AskUserQuestion` buttons. `deploy` refuses an org that already has the real `Extended_Service_Insights_SDM_07a` (the source org, or any org where Service Insights is installed). If the target has no AIO profile, run `python3 org_bootstrap.py apps|wait|authorize --alias <sf alias> --profile <key>` (or `/setup`).
2. **Confirm** what will be created: one workspace "Service Insights", one SDM, 14 `svc_*` data streams/DLOs on the profile's ingest connector, 46 vizzes and 3 dashboards. About 30k rows.
3. **Run** `python3 -m serviceinsights deploy --profile <key>` in the background and report each phase: preflight → data → sdm → semantic → vizzes → dashboards → verify. It takes about 15 minutes, mostly stream activation and ingest.
4. **If a phase fails,** read the error and `status`, check CLAUDE.md Known Pitfalls, fix the cause, and rerun `deploy`. It resumes and never recreates finished assets.
5. **Verify** is part of `deploy`: it waits for ingest, then requires every widget to read back `Ok` and all 29 metrics to return data.
6. **Finish in the UI:** share the workspace (Share → All Internal Users → View; the API rejects sharing).

## The story

- **CSAT is falling:** about 4.5 → 4.2 over the last few months, and escalations are rising.
- **Chat is where it's worst** (Cases → Case Origin filter), and **Complex functionality** inside chat is the steepest (Contact Reason filter).
- **Why:** the chat queue's wait time moved first, then handle time, utilization and declined work (Omni-Channel); first-contact resolution falls with it.
- **Phone is the counter-trend:** its CSAT and FCR improve.
- **Who:** per-agent handle-time differences (Service Reps views). My Service Performance shows the deploying user as one of the agents.

## Ground rules

- Only `reset` deletes, and only what this profile's checkpoint lists.
- The original metrics' quirks are kept (e.g. My Avg Speed to Answer reads as a large total, as in the source).
- Maintainers refresh the package with `python3 -m serviceinsights capture` (the dashboards) and `snapshot` (the data) after changing the seeded story; see `serviceinsights/snapshot.py`.
- If Claude Code's auto mode blocks a write, ask the user to allow `Bash(python3 -m serviceinsights:*)`. Never work around a block.
