# /deploy-agent-analytics — Agentforce analytics with a customer's agent and story

Fills Salesforce's own Agentforce analytics with a customer-specific story: the **Service Agent Analytics** dashboard
(deflection, escalation, abandonment, engagement, success, by day and agent) and **Agentforce Studio → Observe**
(Analytics, Sessions & Intents with each session's transcript, outcome, subagents and actions). It doesn't copy
dashboards: it turns on Salesforce's Agent Analytics (everything in the Help article
*ai.generative_ai_agent_analytics_setup*), installs Salesforce's app, builds a small service agent named for the
customer, and loads about 90 days of synthetic sessions into the standard agent data the dashboards read.

All logic lives in `agentanalytics/` (and the session generator in `agentobs/`). This command only orchestrates.

```
python3 -m agentanalytics demos/{slug} draft --customer C --use-case U --agent-name N --problem P \
        [--industry I] [--from-demo other_slug] [--research quick|detailed|none] [--feedback "..."]
python3 -m agentanalytics demos/{slug} preflight   # read-only: Data Cloud, agent, tracing, provisioning, AIO's objects
python3 -m agentanalytics demos/{slug} run         # everything after the draft, in order; rerun resumes
python3 -m agentanalytics demos/{slug} verify      # rows in the agent DMOs, the Bot row
python3 -m agentanalytics demos/{slug} redate      # the day before a demo: keep end times in step with their dates
python3 -m agentanalytics demos/{slug} remove      # this demo's rows, then AIO's streams/objects when nothing else uses them
```

## What the org needs

A Salesforce org with **Data Cloud** and **Agentforce**, a Salesforce CLI alias, and an AIO connection. On a new SDO,
Q Branch → *Set up your demo org* with **Data Cloud | SDO Full Setup with Sales and Service data streams**,
**Agentforce | Agent Builder 2.0 Example Agents** (it creates the Einstein Agent User the new agent runs as) and
**Headless 360 Surface Demo Connector** gives everything. Tableau Next features are turned on by AIO's org setup
(`org_bootstrap.py features`). An org with the SDO Observability QBrix uses `agentobs` instead (`/seed-service-insights`
style, its own objects).

## Steps

1. **Pick the org.** Show the Salesforce CLI aliases (`sf org list`) and AIO connections with `AskUserQuestion` buttons.
   Create `demos/{slug}/obs_config.json` with `{"org_alias": "<alias>"}`.
2. **Ask for the story inputs:** customer, use case (what the agent handles), the agent's name (the dashboards show it;
   customer-specific or generic, the SE's call), and the problem to show (e.g. "billing disputes escalate and their share
   is growing"). Offer any AIO demo already built for this customer (`demos/*/…_checkpoint.json` with that company) as
   `--from-demo`, so the agent's story matches it.
3. **Draft** with `draft` and show the result: the agent's subagents, the problem subagent, each archetype's quality /
   escalation / intents, one problem conversation, and the simulated rates. `draft --feedback "..."` revises. The draft
   is checked by running it through the generator: the named problem subagent must come out worst.
4. **Run** `run` in the background and report each of its 6 steps. Step 3 waits for Salesforce to provision Session
   Tracing, about 20 minutes on a new org. `run` resumes after a stop.
5. **Check** the last lines: sessions for the agent, the Bot row, and the dashboard's own Deflection / Escalation /
   Abandonment / Engagement rates. Then open Agentforce Studio → Observe → Analytics and Sessions & Intents with the
   agent picked, and the Service Agent Analytics dashboard (Service Agent Analytics workspace). Share the workspace in
   the UI if others need it (no API).
6. **Before a demo** run `redate` (end times are stored; start times are formulas on TODAY).

## Ground rules

- Session Tracing and Audit and Feedback are turned on by clicking Setup's own toggles (Playwright). A metadata deploy
  flips the setting without starting Salesforce's provisioning, and AIO's streams must never be the only source of an
  agent DMO: Data Cloud won't let that mapping be deleted, and Session Tracing then won't turn on again. `setup` refuses
  until Salesforce has provisioned (`--force` skips the check: don't).
- `remove` deletes only this demo's rows and, when no other demo uses them, the mappings, streams, objects and
  permission set AIO created; it never deletes a DMO's last mapping.
- Maintainers refresh the package with `python3 -m agentanalytics capture` (read-only on the Tableau Next & Slack org).
- If Claude Code's auto mode blocks a write, ask the user to allow `Bash(python3 -m agentanalytics:*)`. Never work around a block.
