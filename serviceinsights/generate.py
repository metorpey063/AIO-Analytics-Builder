"""
Service history generator: cases plus the Omni-Channel, case-history, email and CSAT rows behind them.

Deterministic (seeded), dated relative to `today`, and shaped by the story in the demo config:

  what's wrong   CSAT falls and escalations rise over the last `onset` months (accelerating ramp)
  where          one channel (Chat) carries most of it; one contact reason inside it is steepest
  why            that channel's queue wait (speed to answer) moves first, then handle time, utilization
                 and declined work; first-contact resolution falls with it
  counter-trend  one channel (Phone) slightly improves
  who            per-agent handle-time levels; the presenter is one of the agents so My Service
                 Performance (filtered to the viewer, USERID15()) has data

With a Rev Intel demo on the org, cases go on its accounts: the culprit segments' accounts get more of
the culprit-channel cases, the counter-trend segment more phone cases, and the featured account only
closed history (its open-case picture belongs to Rev Intel). Without one, any accounts in the org.

    tables, cases_df = generate(cfg, facts, today)

`facts` comes from seed.facts(): real ids for agents, queues, presence statuses and accounts.
Rows reference cases by their Demo_Case_ID__c; seed.py swaps in the real Case ids after the insert.
"""

import math
import random
from datetime import date, datetime, time, timedelta, timezone

import numpy as np
import pandas as pd

from data_generator import Realism, signal_ramp, signal_scale

DEFAULTS = {
    "customer": "Demo",
    "months": 18,
    "seed": 11,
    "cases_per_weekday": 8.5,          # weekends get 30%
    "survey_response_rate": 0.5,
    "channels": {                      # Case.Origin: share of volume, signal multiplier, Omni work object, queue
        "Chat":    {"share": 0.30, "mult": 1.6,   "work_object": "MessagingSession", "queue": "Messaging", "handle": 840,  "wait": 75},
        "Phone":   {"share": 0.26, "mult": -0.15, "work_object": "VoiceCall",        "queue": "General Voice", "handle": 540, "wait": 45},
        "Email":   {"share": 0.24, "mult": 0.55,  "work_object": "Case",             "queue": "General", "handle": 1260, "wait": 1500},
        "Website": {"share": 0.12, "mult": 0.35,  "work_object": "Case",             "queue": "General", "handle": 1080, "wait": 1800},
        "SMS":     {"share": 0.08, "mult": 0.6,   "work_object": "MessagingSession", "queue": "Messaging", "handle": 660,  "wait": 90},
    },
    "priority_queue": "Priority",      # Critical cases route here
    "case_queue": "General",           # owns new cases whose channel queue can't own a Case (Omni-only queues)
    "reasons": {                       # Case.Reason = Service Insights' Contact Reason; weight, Case.Type
        "Complex functionality":            {"weight": 0.26, "type": "Product Support"},
        "New problem":                      {"weight": 0.22, "type": "Product Support"},
        "Existing problem":                 {"weight": 0.20, "type": "Product Support"},
        "Instructions not clear":           {"weight": 0.18, "type": "Account Support"},
        "User didn't attend training":      {"weight": 0.14, "type": "General"},
    },
    "priorities": {"Critical": 0.06, "High": 0.22, "Medium": 0.48, "Low": 0.24},
    "close_hours": {"Critical": 7, "High": 16, "Medium": 34, "Low": 70},
    "signal": {
        "onset": 5, "duration": 5, "magnitude": 0.55,
        "culprit": {"dimension": "Channel", "value": "Chat"},
        "detail": {"dimension": "Contact Reason", "value": "Complex functionality", "mult": 2.6},
        "counter": {"dimension": "Channel", "value": "Phone"},
        "leading_lead_months": 1,      # queue wait starts this many months before CSAT moves
        "culprit_volume_growth": 0.35, # culprit channel's share grows this much at full signal
        "detail_share_growth": 0.6,    # the detail reason's share of culprit cases grows this much
    },
    "agents": {                        # by User.Name in the org; channels they work, handle-time level
        "Jay Service":    {"channels": ["Chat", "SMS"], "level": 1.05},
        "Linda Service":  {"channels": ["Chat", "SMS", "Email"], "level": 1.25},
        "Brenda Service": {"channels": ["Phone", "Email"], "level": 0.92},
        "Tim Service":    {"channels": ["Phone", "Website"], "level": 1.0},
        "Steven Service": {"channels": ["Email", "Website"], "level": 0.95, "weight": 0.4},
    },
    "presenter_channels": ["Chat", "Email"],   # the running user also works cases (My Service Performance)
    "presence": {"Chat": "Chat - Available", "SMS": "Messaging - Available", "Phone": "Phone - Available",
                 "Email": "Cases - Available", "Website": "Cases - Available",
                 "lunch": "Busy - Lunch", "break": "Busy - Break"},
    "subjects": {
        "Product Support": ["{product} keeps timing out", "Error when saving in {product}", "{product} results don't match",
                            "Can't export from {product}", "{product} stopped syncing overnight", "Feature in {product} not working as expected"],
        "Account Support": ["How do I set up users in {product}?", "Where do I find the {product} settings?",
                            "Question about {product} licensing", "Need help configuring {product}"],
        "General": ["Training session request for {product}", "Onboarding help for new team members", "General question about {product}"],
    },
    "products": ["the platform", "the mobile app", "reporting", "integrations"],
    "csat_question": "How satisfied were you with how we resolved your case?",
    "revintel": {"culprit_pull": 0.7, "counter_pull": 0.6},
}


def merged(cfg):
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    for k, v in (cfg or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("channels", "reasons", "agents"):
            out[k] = {**out[k], **v}
        else:
            out[k] = v
    return out


def _gmt(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _pick(rng, weights):
    keys = list(weights)
    return rng.choices(keys, weights=[weights[k] for k in keys])[0]


def generate(cfg, facts, today=None):
    """Returns ({table: [row dicts]}, cases DataFrame for the verifier)."""
    c = merged(cfg)
    today = today or date.today()
    rng = random.Random(c["seed"])
    nrng = np.random.RandomState(c["seed"])
    slug = facts["slug"]
    sig = c["signal"]
    onset, dur = -abs(sig["onset"]), sig["duration"]
    chans, reasons = c["channels"], c["reasons"]
    mults = [v["mult"] for v in chans.values()] + [sig["detail"]["mult"]]
    scale = signal_scale(sig["magnitude"], mults)
    mag = sig["magnitude"] * scale
    cul, det, ctr = sig["culprit"]["value"], sig["detail"]["value"], sig["counter"]["value"]

    start = date(today.year, today.month, 1)
    for _ in range(c["months"] - 1):
        start = (start - timedelta(days=1)).replace(day=1)
    months = []
    m = start
    while m <= today:
        months.append(m)
        m = (m + timedelta(days=32)).replace(day=1)
    metrics = [{"field": "csat", "base_range": [0.8, 0.95]}, {"field": "handle", "base_range": [10, 20]},
               {"field": "wait", "base_range": [1, 3]}]
    dims = ["Channel", "Contact Reason", "Priority"]
    realism = Realism(metrics, dims, {"Channel": list(chans), "Contact Reason": list(reasons),
                                      "Priority": list(c["priorities"])}, months, seed=c["seed"],
                      strength=c.get("variability", 1.0), neutral={("Channel", cul), ("Contact Reason", det)})

    agents = facts["agents"]                                   # name -> {"id", "channels", "level", "weight"}
    by_channel = {ch: [a for a in agents.values() if ch in a["channels"]] for ch in chans}
    for ch, lst in by_channel.items():
        if not lst:
            raise SystemExit(f"No agent works the {ch} channel; add one in the config's agents")
    queues = facts["queues"]

    # accounts: culprit / counter / other pools (Rev Intel segments), or one pool
    pools = facts["accounts"]                                  # {"culprit": [...], "counter": [...], "other": [...]}
    featured = facts.get("featured_account")
    ri = c["revintel"]

    tables = {k: [] for k in ("Case", "Agent_Work", "Presence", "Case_Update", "Email", "Survey_Question",
                              "Survey_Invitation", "Survey_Subject", "Survey_Response", "Question_Response")}
    qkey = f"svq-{slug}-csat"
    tables["Survey_Question"].append({"Name": c["csat_question"][:80], "Key__c": qkey, "Demo_Id__c": slug,
                                      "Question_Type__c": "CSAT"})
    now = datetime.combine(today, time(0), tzinfo=timezone.utc)
    rows = []
    n = aw = 0
    d = start
    while d < today:
        ramp = signal_ramp(d, today, onset=onset, shape="accelerating", duration=dur)
        lead = signal_ramp(d, today, onset=onset - sig["leading_lead_months"], shape="accelerating", duration=dur)
        season = 1 + 0.08 * math.sin(2 * math.pi * (d.month - 2) / 12)
        lam = c["cases_per_weekday"] * season * (1.0 if d.weekday() < 5 else 0.3)
        shares = {ch: v["share"] * (1 + sig["culprit_volume_growth"] * ramp if ch == cul else 1) for ch, v in chans.items()}
        for _ in range(nrng.poisson(lam)):
            n += 1
            ch = _pick(rng, shares)
            rw = {r: v["weight"] * (1 + sig["detail_share_growth"] * ramp if (ch == cul and r == det) else 1)
                  for r, v in reasons.items()}
            reason = _pick(rng, rw)
            ctype = reasons[reason]["type"]
            prio = _pick(rng, c["priorities"])
            mult = sig["detail"]["mult"] if (ch == cul and reason == det) else chans[ch]["mult"]
            p = ramp * mult * scale                            # primary effect (signed: <0 improves)
            pl = lead * mult * scale                           # leading indicator effect
            row_dims = {"Channel": ch, "Contact Reason": reason, "Priority": prio}
            hour = rng.choice([8, 9, 9, 10, 10, 11, 11, 12, 13, 13, 14, 14, 15, 15, 16, 17, 18, 19, 21])
            created = datetime.combine(d, time(hour, rng.randint(0, 59), rng.randint(0, 59)), tzinfo=timezone.utc)
            agent = rng.choices(by_channel[ch], weights=[a.get("weight", 1) for a in by_channel[ch]])[0]

            # metrics
            csat_level = realism.factor("csat", row_dims, d.replace(day=1))
            csat = 4.4 * csat_level * (1 - 0.55 * p) + nrng.normal(0, 0.4)
            csat = int(min(5, max(1, round(csat))))
            esc = rng.random() < max(0.01, 0.05 + 0.22 * p)
            handle = chans[ch]["handle"] * agent["level"] * realism.factor("handle", row_dims, d.replace(day=1)) \
                * (1 + 0.55 * max(p, -0.2) * 0.7) * nrng.lognormal(0, 0.25)
            wait = chans[ch]["wait"] * realism.factor("wait", row_dims, d.replace(day=1)) \
                * (1 + 1.6 * max(pl, -0.3)) * nrng.lognormal(0, 0.35)
            if prio == "Critical":
                wait *= 0.4
            fcr = rng.random() < min(0.95, max(0.15, 0.70 - 0.38 * p))
            close_h = c["close_hours"][prio] * (1 + 0.9 * max(p, -0.25)) * nrng.lognormal(0, 0.5) * (1.6 if esc else 1)
            closed_at = created + timedelta(hours=close_h)
            reopened = (not fcr) and rng.random() < 0.08 + 0.12 * max(p, 0)
            first_close = created + timedelta(hours=close_h * rng.uniform(0.45, 0.7)) if reopened else closed_at
            is_closed = closed_at < now

            # account
            acct = None
            if pools.get("culprit") or pools.get("other"):
                if ch == cul and pools.get("culprit") and rng.random() < ri["culprit_pull"] * (0.6 + 0.4 * ramp):
                    acct = rng.choice(pools["culprit"])
                elif ch == ctr and pools.get("counter") and rng.random() < ri["counter_pull"]:
                    acct = rng.choice(pools["counter"])
                else:
                    acct = rng.choice(pools.get("other") or pools.get("culprit"))
            if acct and featured and acct == featured and not is_closed:
                acct = rng.choice(pools.get("other") or pools.get("culprit"))   # Rev Intel owns its open cases

            key = f"svc-{slug}-{n:05d}"
            if is_closed:
                status, owner = "Closed", agent["id"]
            elif esc:
                status, owner = "Escalated", agent["id"]
            else:
                status = rng.choice(["New", "Working", "Working", "Waiting on Customer"])
                cq = chans[ch]["queue"] if chans[ch]["queue"] in facts.get("case_queues", queues) else c["case_queue"]
                owner = queues[cq] if status == "New" else agent["id"]
            product = rng.choice(c["products"])
            subject = rng.choice(c["subjects"][ctype]).format(product=product)
            case = {"Demo_Case_ID__c": key, "Subject": subject[:255],
                    "Description": f"{subject}. Reported through {ch.lower()}.", "Status": status, "Origin": ch,
                    "Priority": prio, "Type": ctype, "Reason": reason, "IsEscalated": "true" if esc else "false",
                    "OwnerId": owner, "BusinessHoursId": facts["business_hours"], "CreatedDate": _gmt(created)}
            if acct:
                case["AccountId"] = acct
            if is_closed:
                case["ClosedDate"] = _gmt(closed_at)
            tables["Case"].append(case)

            # Omni work: an optional declined offer, the main item, and sometimes a reassignment
            q = queues[c["priority_queue"]] if prio == "Critical" and c["priority_queue"] in queues else queues[chans[ch]["queue"]]
            req = created + timedelta(seconds=rng.randint(5, 40))
            items = []
            if rng.random() < max(0.01, 0.04 + 0.12 * max(pl, 0)):
                other = rng.choice([a for a in by_channel[ch] if a is not agent] or [agent])
                items.append((other, "Declined", req, None, 0))
            assignees = [agent]
            if rng.random() < 0.10 + 0.14 * max(p, 0):
                assignees.append(rng.choice([a for a in by_channel[ch] if a is not agent] or [agent]))
            t = req
            for i, who in enumerate(assignees):
                acc = t + timedelta(seconds=max(3, wait if i == 0 else wait * 0.4))
                ht = handle / len(assignees) * (agent["level"] if who is agent else who["level"]) / agent["level"]
                end = acc + timedelta(seconds=ht)
                st = "Closed" if (is_closed or end < now) else "Opened"
                items.append((who, st, t, acc, ht))
                t = end + timedelta(minutes=rng.randint(5, 90))
            for who, st, rq, acc, ht in items:
                aw += 1
                tables["Agent_Work"].append({
                    "Name": f"AW-{aw:06d}", "Key__c": f"svw-{slug}-{aw:06d}", "Demo_Id__c": slug, "User_Id__c": who["id"],
                    "Queue_Id__c": q, "Related_To_Id__c": key, "Related_To_Object__c": chans[ch]["work_object"],
                    "Status__c": st, "Request_DateTime__c": _gmt(rq),
                    "Accept_DateTime__c": _gmt(acc) if acc else "",
                    "Close_DateTime__c": _gmt(acc + timedelta(seconds=ht)) if acc and st == "Closed" else "",
                    "Handle_Time__c": int(ht) if acc else "", "Active_Time__c": int(ht * rng.uniform(0.7, 0.85)) if acc else "",
                    "Speed_To_Answer__c": int((acc - rq).total_seconds()) if acc else ""})

            # case history: Closed rows (first close is the earliest; a reopen closes again later)
            if first_close < now:
                for i, at in enumerate([first_close] + ([closed_at] if reopened and is_closed else [])):
                    tables["Case_Update"].append({"Name": f"{key}-u{i + 1}", "Key__c": f"{key}-u{i + 1}", "Demo_Id__c": slug,
                                                  "Case_Id__c": key, "Status__c": "Closed", "Previous_Update__c": _gmt(at)})

            # emails: one for a first-contact resolution, more otherwise
            n_mail = 1 if (fcr and is_closed) else (rng.randint(2, 4) if is_closed else rng.randint(1, 2))
            span = ((closed_at if is_closed else now) - created).total_seconds()
            for i in range(n_mail):
                at = created + timedelta(seconds=span * (i / max(1, n_mail)) + 60)
                tables["Email"].append({"Name": f"{key}-e{i + 1}", "Key__c": f"{key}-e{i + 1}", "Demo_Id__c": slug,
                                        "Case_Id__c": key, "Message_Date__c": _gmt(at), "Subject__c": f"RE: {subject}"[:255],
                                        "Is_Incoming__c": "true" if i % 2 == 0 else "false"})

            # CSAT survey on some closed cases
            responded = is_closed and rng.random() < c["survey_response_rate"]
            if responded:
                sent = closed_at + timedelta(hours=1)
                done = sent + timedelta(hours=rng.uniform(1, 60))
                if done >= now:
                    responded = False
                else:
                    inv, resp = f"{key}-inv", f"{key}-resp"
                    tables["Survey_Invitation"].append({"Name": inv, "Key__c": inv, "Demo_Id__c": slug, "Sent_Date__c": _gmt(sent)})
                    tables["Survey_Subject"].append({"Name": f"{key}-subj", "Key__c": f"{key}-subj", "Demo_Id__c": slug,
                                                     "Subject_Id__c": key, "Subject_Object__c": "Case", "Parent_Id__c": inv})
                    tables["Survey_Response"].append({"Name": resp, "Key__c": resp, "Demo_Id__c": slug,
                                                      "Invitation_Id__c": inv, "Completion__c": _gmt(done)})
                    tables["Question_Response"].append({"Name": f"{key}-qr", "Key__c": f"{key}-qr", "Demo_Id__c": slug,
                                                        "Response_Id__c": resp, "Question_Id__c": qkey, "Number_Value__c": csat})

            rows.append({"Date": d, "Channel": ch, "Contact Reason": reason, "Priority": prio, "Case Type": ctype,
                         "Agent": agent["name"], "Account": acct,
                         "Avg CSAT": csat if responded else np.nan, "Escalation Rate": 1.0 if esc else 0.0,
                         "Avg Handle Time (min)": handle / 60, "Avg Speed to Answer (min)": wait / 60,
                         "First Contact Resolution": (1.0 if fcr else 0.0) if is_closed else np.nan})
        d += timedelta(days=1)

    _presence(tables, c, facts, start, today, slug, rng, sig, scale)
    return tables, pd.DataFrame(rows)


def _presence(tables, c, facts, start, today, slug, rng, sig, scale):
    """One online block, a lunch and a break per agent per weekday. Agents on the culprit channel run
    closer to capacity (less idle, more at-capacity time) as the signal builds."""
    st = facts["presence_statuses"]
    cul = sig["culprit"]["value"]
    k = 0
    d = start
    while d < today:
        if d.weekday() < 5:
            ramp = signal_ramp(d, today, onset=-abs(sig["onset"]) - sig["leading_lead_months"], shape="accelerating",
                               duration=sig["duration"])
            for a in facts["agents"].values():
                if rng.random() < 0.06:          # a day off now and then
                    continue
                main = a["channels"][0]
                load = ramp * scale * (c["channels"][cul]["mult"] if cul in a["channels"] else 0.2)
                begin = datetime.combine(d, time(rng.choice([7, 8, 8, 8, 9]), rng.randint(0, 50)), tzinfo=timezone.utc)
                lo, hi = c.get("online_hours", [6.8, 8.2])   # hours a day on this queue (part-time on it: shorter)
                online = rng.uniform(lo, hi) * 3600
                idle = online * max(0.05, rng.uniform(0.28, 0.38) * (1 - 0.6 * load))
                cap = online * min(0.6, rng.uniform(0.06, 0.12) + 0.32 * load)
                blocks = [(c["presence"][main], begin, online, idle, cap, "false")]
                if online > 5 * 3600:   # a full shift: lunch and a break; a short block: one break
                    blocks += [(c["presence"]["lunch"], begin + timedelta(hours=4), rng.uniform(30, 55) * 60, 0, 0, "true"),
                               (c["presence"]["break"], begin + timedelta(hours=6.5), rng.uniform(10, 20) * 60, 0, 0, "true")]
                else:
                    blocks.append((c["presence"]["break"], begin + timedelta(seconds=online * 0.55), rng.uniform(10, 20) * 60, 0, 0, "true"))
                for label, s, dur, idl, cp, away in blocks:
                    k += 1
                    tables["Presence"].append({
                        "Name": f"PR-{k:06d}", "Key__c": f"svp-{slug}-{k:06d}", "Demo_Id__c": slug, "User_Id__c": a["id"],
                        "Status_Id__c": st[label], "Status_Start__c": _gmt(s), "Status_End__c": _gmt(s + timedelta(seconds=dur)),
                        "Status_Duration__c": int(dur), "Idle_Duration__c": int(idl), "At_Capacity_Duration__c": int(cp),
                        "Is_Away__c": away})
        d += timedelta(days=1)


METRIC_CONFIG = [
    {"label": "Avg CSAT", "sentiment": "up_is_good", "is_primary": True},
    {"label": "Escalation Rate", "sentiment": "up_is_bad"},
    {"label": "Avg Speed to Answer (min)", "sentiment": "up_is_bad"},
    {"label": "Avg Handle Time (min)", "sentiment": "up_is_bad"},
    {"label": "First Contact Resolution", "sentiment": "up_is_good"},
]


def generate_verified(cfg, facts, today=None, tries=4):
    """Draw, check the story, redraw a miss with the next seed (like data_generator); keep the first pass,
    else the draw with the fewest failures. Returns (tables, cases_df, report, seed used)."""
    from signal_verifier import format_report  # noqa: F401  (report text is the caller's)
    base = merged(cfg)["seed"]
    best = None
    for i in range(tries):
        seed = base + i
        tables, df = generate({**(cfg or {}), "seed": seed}, facts, today)
        rep = verify(df, cfg, today)
        if rep["ok"]:
            return tables, df, rep, seed
        if best is None or len(rep["failures"]) < len(best[2]["failures"]):
            best = (tables, df, rep, seed)
        if not rep.get("fixable_by_redraw", True):
            break
    return best


def verify(cases_df, cfg, today=None):
    """The story check: signal_verifier on the case table (culprit channel, drill-down reason)."""
    from signal_verifier import verify_signal
    c = merged(cfg)
    s = c["signal"]
    return verify_signal(cases_df, METRIC_CONFIG, ["Channel", "Contact Reason", "Priority"],
                         {"culprit": s["culprit"], "culprit_detail": s["detail"]},
                         onset_months=s["onset"], today=today, signal_dims=["Channel", "Contact Reason"])


def story_numbers(cases_df, cfg, today=None):
    """What the walkthrough says: the last 3 whole months vs. the 12 months before the onset, by channel and overall."""
    c = merged(cfg)
    today = today or date.today()
    df = cases_df.copy()
    df["_m"] = [(today.year - x.year) * 12 + (today.month - x.month) for x in df["Date"]]
    on = c["signal"]["onset"]
    recent, base = df[(df["_m"] >= 1) & (df["_m"] <= 3)], df[(df["_m"] >= on) & (df["_m"] < on + 12)]   # whole months only
    out = {}
    for label, sel in [("All", None)] + [(ch, ch) for ch in c["channels"]]:
        r = recent if sel is None else recent[recent["Channel"] == sel]
        b = base if sel is None else base[base["Channel"] == sel]
        out[label] = {m["label"]: (round(float(b[m["label"]].mean()), 3), round(float(r[m["label"]].mean()), 3))
                      for m in METRIC_CONFIG}
        out[label]["cases/month"] = (round(len(b) / 12, 1), round(len(r) / 3, 1))
    det = c["signal"]["detail"]["value"]
    r = recent[(recent["Channel"] == c["signal"]["culprit"]["value"]) & (recent["Contact Reason"] == det)]
    b = base[(base["Channel"] == c["signal"]["culprit"]["value"]) & (base["Contact Reason"] == det)]
    out[f"{c['signal']['culprit']['value']} x {det}"] = {"Avg CSAT": (round(float(b["Avg CSAT"].mean()), 3),
                                                                        round(float(r["Avg CSAT"].mean()), 3))}
    return out
