"""Revenue Intelligence demo data engine — one CLI for the /update-rev-intel skill and the web UI.

    python3 -m revintel <demo_folder> inspect            # read-only org survey (JSON report in out/)
    python3 -m revintel <demo_folder> draft [--feedback "…"]   # Claude drafts config.json from the answers + inspect
    python3 -m revintel <demo_folder> plan [--json]      # generate + story stats + CSVs, no org writes
    python3 -m revintel <demo_folder> apply              # write CRM data (checkpointed, insert-only, backups)
    python3 -m revintel <demo_folder> team <phase>       # people (users + lead roles) | quotas | reassign
    python3 -m revintel <demo_folder> roll [--apply] [--date YYYY-MM-DD [--allow-future]] [--close today=3,2026-11-04=1] [--close-only] [--keep "name,name"] [--refresh]   # play the days since the last roll forward, optionally closing deals on given dates (dry run unless --apply)
    python3 -m revintel <demo_folder> add [--apply] [--count N]    # add new expansion deals (dry run unless --apply)
    python3 -m revintel <demo_folder> refresh [--plan] [--skip-sync]   # Data Sync + CRMA recipes in order
    python3 -m revintel <demo_folder> reset              # delete pool opps/contacts/activities (date refresh)
    python3 -m revintel <demo_folder> walkthrough        # write the demo click path ({slug}_demo_walkthrough.html)
    python3 -m revintel <demo_folder> ed-fields [--values|--refresh-counts] [--apply]   # the Opportunity fields an ED win-likelihood model needs, or (--values) their values on the open deals (dry run unless --apply)
    python3 -m revintel <demo_folder> inspector-fix [--apply]   # name the Inspector component's days-since column (it reads "–"); dry run unless --apply
    python3 -m revintel <demo_folder> touches [--apply]    # the featured deal's overdue task, blank next step and cases (dry run unless --apply)
    python3 -m revintel <demo_folder> ed-dataset [--rows N] [--seed N] [--check|--load]   # Einstein Discovery win-likelihood training data (CSV + data dictionary)
    python3 -m revintel <demo_folder> lifecycle [--apply] [--reset] | --load   # quotes, contracts, projects on the demo's accounts; --load: CRMA dataset + Account Lifecycle dashboard
    python3 -m revintel <demo_folder> business-unit [--apply]   # Opportunity.Business_Unit__c from each deal's largest product (BUSINESS_UNITS)
    python3 -m revintel <demo_folder> digest [--apply] [--send] [--preview] [--remove]   # 6:30 AM email of each rep's alerts to the presenter (Apex, scheduled)
    python3 -m revintel <demo_folder> cases [--apply] [--reset]    # support cases for the demo accounts (dry run unless --apply)
    python3 -m revintel <demo_folder> opty360 [--plan] [--account "Name"]   # Opportunity 360 CRMA dashboard for the Opportunity page
    python3 -m revintel <demo_folder> account360 [--plan] [--account "Name"]   # Account 360 CRMA dashboard for the Account page (its own app)
    python3 -m revintel <demo_folder> agent [--sdm API] [--profile key] [--only 1,4] [--list]   # ask the talk track's questions to Concierge and check the answers (read-only)
    python3 -m revintel <demo_folder> agent-model [--apply|--reset] [--profile key]   # the team's RI data as a Tableau Next semantic model for Concierge (dry run unless --apply)
    python3 -m revintel <demo_folder> screenshots [--only 1,4] [--headed] [--list] [--debug]   # capture each step's dashboard (read-only), embed in the walkthrough

The demo folder holds the customer config (config.py / *_config.py / config.json), pool seed
files and out/. Add --today to re-anchor dates to today (a date refresh: reset, then apply --today).
Commands never prompt; they exit non-zero with a clear message on failure.
"""

import os
import sys


def main(argv):
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        sys.exit(__doc__)
    demo, cmd = os.path.abspath(argv[0]), argv[1]
    if not os.path.isdir(demo):
        sys.exit(f"Demo folder not found: {demo}")
    os.environ["REVINTEL_DEMO"] = demo
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    if cmd == "plan":
        from revintel import build
        build.plan(json_out="--json" in argv)
    elif cmd == "apply":
        from revintel import apply as A, build
        A.apply(build.plan())
    elif cmd == "reset":
        from revintel import apply as A
        A.reset()
    elif cmd == "team":
        from revintel import team
        team.run(argv[2] if len(argv) > 2 else None)
    elif cmd == "roll":
        from revintel import roll
        roll.run(apply="--apply" in argv, refresh="--refresh" in argv, force="--force" in argv,
                 on=argv[argv.index("--date") + 1] if "--date" in argv else None,
                 close=argv[argv.index("--close") + 1] if "--close" in argv else None,
                 close_only="--close-only" in argv,
                 keep=argv[argv.index("--keep") + 1] if "--keep" in argv else None,
                 max_deal=int(argv[argv.index("--max-deal") + 1]) if "--max-deal" in argv else None,
                 allow_future="--allow-future" in argv)
    elif cmd == "add":
        from revintel import adddeals
        adddeals.run(apply="--apply" in argv, force="--force" in argv,
                    count=int(argv[argv.index("--count") + 1]) if "--count" in argv else None,
                    on=argv[argv.index("--date") + 1] if "--date" in argv else None)
    elif cmd == "refresh":
        import crma_refresh
        from revintel.config import C
        crma_refresh.refresh(C.ORG_ALIAS, C.REFRESH_APPS, plan_only="--plan" in argv, skip_sync="--skip-sync" in argv)
        if "--plan" not in argv:   # EAM's account signals changed: reload the Concierge model, if this demo has one
            from revintel import agent_model
            agent_model.refresh_after("the refresh")
    elif cmd == "draft":
        from revintel import draft
        fb = argv[argv.index("--feedback") + 1] if "--feedback" in argv else None
        draft.run(fb)
    elif cmd == "walkthrough":
        from revintel import walkthrough
        walkthrough.run()
    elif cmd == "ed-fields":
        from revintel import ed_fields
        ed_fields.run(apply="--apply" in argv, values="--values" in argv, counts="--refresh-counts" in argv)
    elif cmd == "inspector-fix":
        from revintel import inspector_fix
        inspector_fix.run(apply="--apply" in argv)
    elif cmd == "touches":
        from revintel import touches
        touches.run(apply="--apply" in argv)
    elif cmd == "ed-dataset":
        from revintel import ed_dataset
        ed_dataset.run(rows=int(argv[argv.index("--rows") + 1]) if "--rows" in argv else 3500,
                       seed=int(argv[argv.index("--seed") + 1]) if "--seed" in argv else 11, only_check="--check" in argv, load="--load" in argv, retire_only="--retire" in argv)
    elif cmd == "lifecycle":
        from revintel import lifecycle
        if "--load" in argv:
            lifecycle.load_dashboard()
        else:
            lifecycle.run(apply="--apply" in argv, reset="--reset" in argv)
    elif cmd == "business-unit":
        from revintel import business_unit
        business_unit.run(apply="--apply" in argv)
    elif cmd == "digest":
        from revintel import digest
        digest.run(apply="--apply" in argv, send="--send" in argv, remove="--remove" in argv, show="--preview" in argv)
    elif cmd == "cases":
        from revintel import cases
        cases.run(apply="--apply" in argv, reset="--reset" in argv, escalated="--sync-escalated" in argv)
    elif cmd == "opty360":
        from revintel import opty360
        opty360.run(plan="--plan" in argv, account=argv[argv.index("--account") + 1] if "--account" in argv else None)
    elif cmd == "account360":
        from revintel import account360
        account360.run(plan="--plan" in argv, account=argv[argv.index("--account") + 1] if "--account" in argv else None)
    elif cmd == "agent-model":
        from revintel import agent_model
        agent_model.run(apply="--apply" in argv, reset_="--reset" in argv,
                        profile=argv[argv.index("--profile") + 1] if "--profile" in argv else None)
    elif cmd == "agent":
        from revintel import agent
        agent.run(sdm=argv[argv.index("--sdm") + 1] if "--sdm" in argv else None,
                  profile=argv[argv.index("--profile") + 1] if "--profile" in argv else None,
                  only={int(x) for x in argv[argv.index("--only") + 1].split(",")} if "--only" in argv else None,
                  list_only="--list" in argv)
    elif cmd == "screenshots":
        from revintel import screenshots
        screenshots.run(only=argv[argv.index("--only") + 1].split(",") if "--only" in argv else None,
                        headed="--headed" in argv, list_only="--list" in argv, debug="--debug" in argv)
    elif cmd == "inspect":
        from revintel import inspect_org
        inspect_org.run()
    else:
        sys.exit(f"Unknown command {cmd!r}.\n{__doc__}")


if __name__ == "__main__":
    main(sys.argv[1:])
