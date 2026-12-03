"""The touches that make the featured deal findable from every starting point of the talk track.

    python3 -m revintel <demo> touches            # dry run: show what would change
    python3 -m revintel <demo> touches --apply    # write it (idempotent; safe to run after every roll / add / apply)

The walkthrough picks one featured account and its open renewal (`out/featured.json`, written by `walkthrough`).
Four things point at that deal:
  - an open task on the renewal that is overdue by more than the Command Center's 12 days, on a contact of the account
    (Sales Rep Command Center → Overdue Activities; Account Management's Inspector counts overdue activities by
    contact, so a task with no contact is dropped)
  - a logged call (an Event) on the renewal `last_touch_days` ago, so the opportunity has a last activity (Opportunity.LastActivityDate
    counts only closed activity, so the open overdue task alone leaves it blank, and the win-likelihood model's "Days Since
    Last Activity" formula with it). Dated beyond three weeks back (default 31 days): Activity2 flags any past-dated activity from
    the last ~22-28 days as overdue (a completed Task, even an Event), so a more recent call would be counted by the Inspector with
    the real overdue task
  - a blank Next Step (Revenue Insights → Opportunities Needing My Attention → No Next Step; "No Activity" counts
    activity on the opportunity, so the overdue task keeps the deal off that tab by design)
  - support cases on the demo's accounts, the featured account's escalated (`cases`)
  - the IsEscalated checkbox on every escalated case (the Inspector counts the checkbox, not Status)
`roll` rewrites a deal's Next Step when it moves its close date and keeps a deal's task dates fixed, so this
runs at the end of every `roll --apply`; run it again after `add` or `apply`. Tune with `FEATURED` in the demo config:
    FEATURED = {"enabled": True, "overdue_days": 19, "clear_next_step": True, "cases": True,
                "task_subject": "Please validate opportunity: confirm the decision maker and renewal timeline"}
After it, run `refresh`: the dashboards only see the changes after Data Sync + the recipes.
"""

import json
import os
from collections import Counter
from datetime import date, timedelta

from revintel.config import C, OUT, opt
from revintel import apply as A

DEFAULTS = {"enabled": True, "overdue_days": 19, "clear_next_step": True, "cases": True, "last_touch_days": 31,
            "task_subject": "Please validate opportunity: confirm the decision maker and renewal timeline",
            "touch_subject": "Call – renewal scope check-in (left voicemail)"}
MIN_OVERDUE = 13   # the Command Center's Overdue Activities counts tasks overdue for more than 12 days


def settings():
    return {**DEFAULTS, **(opt("FEATURED", {}) or {})}


def featured():
    """The featured account and renewal the walkthrough chose (builds the walkthrough first if it hasn't run)."""
    path = os.path.join(OUT, "featured.json")
    if not os.path.exists(path):
        from revintel import walkthrough
        walkthrough.build()
    return json.load(open(path)) if os.path.exists(path) else None


def _contact(account_id):
    """The contact the account's activities already name (the rep's main contact), else its first contact."""
    rows = A.query(f"SELECT WhoId FROM Task WHERE AccountId = '{account_id}' AND WhoId != null")
    rows += A.query(f"SELECT WhoId FROM Event WHERE AccountId = '{account_id}' AND WhoId != null")
    if rows:
        return Counter(r["WhoId"] for r in rows).most_common(1)[0][0]
    c = A.query(f"SELECT Id FROM Contact WHERE AccountId = '{account_id}' ORDER BY CreatedDate LIMIT 1")
    return c[0]["Id"] if c else None


def run(apply=False, quiet=False):
    cfg = settings()
    say = (lambda *a: None) if quiet else print
    if not cfg["enabled"]:
        say("Featured-deal touches are off (FEATURED.enabled).")
        return
    f = featured()
    if not f or not f.get("opp_ext"):
        say("No featured renewal yet (the walkthrough found no account with a dropped product and an open renewal).")
        return
    opp = A.query("SELECT Id, Name, OwnerId, AccountId, NextStep, StageName FROM Opportunity "
                  f"WHERE Demo_External_ID__c = '{f['opp_ext']}'")
    if not opp:
        say(f"The featured renewal {f['opp_ext']} isn't in the org.")
        return
    opp = opp[0]
    say(f"Featured deal: {opp['Name']} ({opp['StageName']})  {'' if apply else '[DRY RUN, nothing is written]'}")
    done = []

    # 1. the overdue task, on a contact of the account
    due = (date.today() - timedelta(days=int(cfg["overdue_days"]))).isoformat()
    who = _contact(opp["AccountId"])
    tasks = A.query("SELECT Id, ActivityDate, WhoId FROM Task WHERE IsClosed = false AND "
                    f"WhatId = '{opp['Id']}' AND Subject LIKE 'Please validate opportunity%'")
    if not tasks:
        say(f"  + overdue task, due {due}, on contact {who}")
        if apply:
            A.sf("data", "create", "record", "-s", "Task", "-v",
                 f"Subject='{cfg['task_subject']}' Status='Not Started' Priority='High' ActivityDate={due} "
                 f"OwnerId={opp['OwnerId']} WhatId={opp['Id']}" + (f" WhoId={who}" if who else ""))
        done.append("task")
    else:
        t = tasks[0]
        fix = {}
        if (date.today() - date.fromisoformat(t["ActivityDate"])).days < MIN_OVERDUE:
            fix["ActivityDate"] = due   # the roll moved the calendar on: it is no longer overdue enough
        if not t.get("WhoId") and who:
            fix["WhoId"] = who
        if fix:
            say(f"  ~ overdue task {t['Id']}: {fix}")
            if apply:
                A.sf("data", "update", "record", "-s", "Task", "-i", t["Id"], "-v", " ".join(f"{k}={v}" for k, v in fix.items()))
            done.append("task")
        else:
            say(f"  = overdue task already there ({t['ActivityDate']})")

    # 1b. a logged call (an Event), so the deal has a last activity. Not a completed Task: Activity2 flags a Task that was
    # completed after its due date, in the last three weeks, as overdue, and the Inspector would count it with the real one
    if int(cfg.get("last_touch_days") or 0):
        last = A.query(f"SELECT LastActivityDate FROM Opportunity WHERE Id = '{opp['Id']}'")[0]["LastActivityDate"]
        old_tasks = A.query("SELECT Id FROM Task WHERE IsClosed = true AND "
                            f"WhatId = '{opp['Id']}' AND Subject = '{cfg['touch_subject']}'")   # an earlier version logged a Task
        for t in old_tasks:
            say("  - remove the completed-task version of the last touch (it counted as overdue)")
            if apply:
                A.sf("data", "delete", "record", "-s", "Task", "-i", t["Id"])
        events = A.query(f"SELECT Id, StartDateTime FROM Event WHERE WhatId = '{opp['Id']}' AND Subject = '{cfg['touch_subject']}'")
        when = (date.today() - timedelta(days=int(cfg["last_touch_days"]))).isoformat()
        if events and events[0]["StartDateTime"][:10] > when:   # logged too recently: it would sit inside the window Activity2 calls overdue
            say(f"  ~ move the logged call from {events[0]['StartDateTime'][:10]} to {when} (past the overdue window)")
            if apply:
                A.sf("data", "update", "record", "-s", "Event", "-i", events[0]["Id"], "-v", f"StartDateTime={when}T15:00:00.000Z")
            done.append("last touch")
        elif old_tasks or (not last and not events):
            say(f"  + logged call (event) on {when} (the deal has no last activity)")
            if apply:
                A.sf("data", "create", "record", "-s", "Event", "-v",
                     f"Subject='{cfg['touch_subject']}' StartDateTime={when}T15:00:00.000Z DurationInMinutes=15 "
                     f"OwnerId={opp['OwnerId']} WhatId={opp['Id']}" + (f" WhoId={who}" if who else ""))
            done.append("last touch")
        else:
            say(f"  = last activity {last}")

    # 2. no next step
    if cfg["clear_next_step"]:
        if opp.get("NextStep"):
            say("  ~ clear Next Step (Revenue Insights → No Next Step)")
            if apply:
                A.sf("data", "update", "record", "-s", "Opportunity", "-i", opp["Id"], "-v", "NextStep=''")
            done.append("next step")
        else:
            say("  = Next Step already blank")

    # 3. support cases, and the escalated checkbox
    if cfg["cases"]:
        from revintel import cases
        have = A.query(f"SELECT COUNT(Id) n FROM Case WHERE {cases.mine()}")
        if int(have[0]["n"]) == 0:
            say("  + support cases for the demo accounts")
            if apply:
                cases.run(apply=True)
            done.append("cases")
        else:
            say(f"  = {have[0]['n']} support cases already there")
        todo = A.query("SELECT COUNT(Id) n FROM Case WHERE Account.Demo_External_ID__c != null AND Status = 'Escalated' "
                       "AND IsEscalated = false")
        if int(todo[0]["n"]):
            say(f"  ~ tick IsEscalated on {todo[0]['n']} escalated cases")
            if apply:
                cases.sync_escalated(apply=True)
            done.append("escalated")
    if not done:
        say("Nothing to change.")
    elif apply:
        say("Done. Run `refresh` so Revenue Insights and Account Management see it (about 45-60 minutes).")
    else:
        say("Dry run. Add --apply to write it.")
