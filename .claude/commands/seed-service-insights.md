# /seed-service-insights — Real service history for an org's Service Insights

Loads a story into the org's **real** Tableau Next Service Insights (Cases, Omni-Channel, My Service Performance), for full demos where the analytics should sit on actual CRM cases (and, with a Rev Intel demo, on the same accounts Account 360 shows). For a quick standalone copy on any org, use `/deploy-service-insights` instead.

- **Cases** go into CRM (`Case.Demo_Case_ID__c = svc-{slug}-…`).
- **Agent Work, presence, case history, emails and CSAT surveys** can't be created with history over the API, so they go through 9 `AIO_Svc_*__c` custom objects, SalesforceDotCom data streams and mappings onto the standard DMOs, the SDO Agentforce Observability QBrix pattern.

It writes to the org (metadata, records, data streams, mappings), so confirm before `apply`, `reset` or `remove`. All logic lives in `serviceinsights/seed.py` (story generator `generate.py`, objects `objects.py`); this command only orchestrates.

```
python3 -m serviceinsights seed demos/{slug} plan       # read-only dry run: generate, story check, preflight
python3 -m serviceinsights seed demos/{slug} apply      # metadata -> cases -> service rows -> links -> streams -> mappings -> sync
python3 -m serviceinsights seed demos/{slug} verify     # rows per DMO, monthly metrics from the live SDM, dashboard widgets
python3 -m serviceinsights seed demos/{slug} refresh    # run the data streams again
python3 -m serviceinsights seed demos/{slug} reset      # delete this demo's cases and service rows (keeps the setup)
python3 -m serviceinsights seed demos/{slug} remove     # reset, then delete mappings, streams and metadata
python3 -m serviceinsights seed demos/{slug} flows-restore   # put back Case flows a stopped apply left paused
```

## Steps

1. **Config.** Create `demos/{slug}/service_config.json` with `org_alias` and, to share a Rev Intel demo's accounts, `revintel_demo`. Customer flavour (`customer`, `products`, `subjects`, `csat_question`) and story settings override `serviceinsights/generate.py` `DEFAULTS`. Example: `demos/osmose_service/service_config.json`.
2. **Plan** (read-only) and show the user:
   - the row counts
   - the story check (`signal_verifier`: culprit channel, drill-down reason, counter-trend)
   - the "what the dashboards should show" numbers
   - the preflight: storage, Case triggers and flows, Set Audit Fields
3. **Apply** after the user confirms, in the background. It pauses the org's active Case-triggered flows only while the cases load and restores their exact versions. In SDO orgs those flows reassign owners, clear `IsEscalated`, add SLA milestones and start live Omni routing on inserted cases. Steps are checkpointed (`demos/{slug}/service_checkpoint.json`), so a rerun resumes.
4. **Verify** after the streams sync (~5–15 min). Every DMO count must match the plan and the live SDM's monthly metrics should show the story. If a stream synced before the survey-link step finished, run `refresh` and verify again.
5. With a Rev Intel demo, its Account 360 shows the new cases after `python3 -m revintel demos/{revintel_demo} refresh`.

## Ground rules

- Rev Intel's `cases` / `touches` ignore cases with `Demo_Case_ID__c` set, so the two never delete each other's data.
- `reset` and `remove` delete only rows tagged with this demo (`Demo_Id__c`, `svc-{slug}-…`).
- Known Pitfalls covers the API rules this depends on (CRM stream primary keys, DMO mapping payloads, Case-owner queues).
