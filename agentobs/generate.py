"""
Synthetic Agentforce sessions for the SDO Agentforce Observability QBrix objects (SDO_Analytics_AIAgent*_v2__c).

The Optimization analyzer never scores synthetic sessions, so everything the Agentforce Studio dashboards show
is pre-baked here (see the agentforce-observability-data skill's playbook): each session is two participants,
TURN interactions plus one SESSION_END, Input/Output messages, TOPIC/LLM/ACTION steps, and 1-3 moments. A
moment is the dashboard's unit: it carries exactly two tag associations, an intent (tag under
AIE_Request_Category_<agent>) and a Quality_Score 1-5. The story is which score each intent gets.

Rules this follows (each one blanks a dashboard if broken):
  - enum values as live AIPlatform rows have them: Input/Output, text/plain, TURN, TOPIC_STEP/LLM_STEP/ACTION_STEP,
    AGENT/USER, end type resolved/escalated
  - AGENT participant = the deployed agent's GenAiPlannerDefinition Id; USER participant = a real record Id
  - optional session fields carry the literal NOT_SET (empty drops the session from Analytics)
  - telemetry trace fields are filled (synthetic ids) or the trace view won't open
  - dates are Start_Days (negative, >= 1 day back) + a GMT wall-clock time; the *_Timestamp__c formulas add TODAY,
    so End_Timestamp__c (a plain field) is written from the same day offset (seed.py `redate` refreshes it)
Rows link by External_ID__c (uuid5, seeded: the same config always gives the same keys).

cfg "std_scorers": true (agentanalytics turns it on) also writes Salesforce's session scorers, which the Service
Agent Analytics dashboards count: a session-level std_Deflection_Score 1-5 (above 3 = deflected), std_Escalation_Score
and std_Abandonment_Score TRUE/FALSE, and the escalated sessions' SESSION_END step named CLOSED_TRANSFERRED. They
draw from their own random stream, so the rest of the data is the same with or without them.

    sessions, tables = generate(cfg, facts)
"""

import random
import uuid
from datetime import date, datetime, time, timedelta

NS = uuid.UUID("6f1b3c2e-0d6a-4c1e-9a7e-5b2f1c0e9d11")


def _id(*parts):
    return str(uuid.uuid5(NS, "|".join(map(str, parts))))


def _hms(dt):
    return dt.strftime("%H:%M:%S")


def generate(cfg, facts, today=None):
    """Returns (session summaries for the story check, {object key: [row dicts]})."""
    today = today or date.today()
    rng = random.Random(cfg.get("seed", 7))
    tag = cfg["demo_tag"]
    agent = cfg["agent_api"]
    version = facts.get("agent_version") or f"{agent}_v1"
    planner = facts["planner_id"]
    users = facts["user_ids"]
    owner = facts.get("session_owner") or users[0]
    q_def, q_tags = facts["quality_def"], facts["quality_tags"]       # Quality_Score definition key, {'1'..'5': key}
    T = {k: [] for k in ("sess", "part", "inter", "msg", "step", "mom", "mi", "ta", "tag", "td", "tda")}

    org_id = cfg.get("org_id")   # AIO's own objects carry the org Id (External_Source_Id__c); the QBrix's data kit adds it
    def row(kind, **kw):
        kw["Demo_Identifier__c"] = tag
        if org_id:
            kw["External_Source_Id__c"] = org_id
        T[kind].append(kw)
        return kw

    # the agent's intent definition, its two definition associations, and one tag per intent value
    created = -int(cfg.get("days", 90)) - 5
    aie = _id(tag, "aie_def")
    row("td", Name=f"AIE_Request_Category_{agent}"[:80], External_ID__c=aie, Developer_Name__c=f"AIE_Request_Category_{agent}",
        Name__c="Optimization Request Category", Data_Type__c="Text", Source_Type__c="Generated",
        Description__c="The request-category is a cluster of agent events (for example Moments) that share the same intent.",
        Created_Days__c=created, Created_Time__c="12:00:00")
    tda_aie, tda_q = _id(tag, "tda_aie"), _id(tag, "tda_q")
    row("tda", Name=f"{agent} intent"[:80], External_ID__c=tda_aie, AI_Agent_Api_Name__c=agent, AI_Agent_Tag_Definition_Id__c=aie,
        Created_Days__c=created, Created_Time__c="12:00:00")
    row("tda", Name=f"{agent} quality"[:80], External_ID__c=tda_q, AI_Agent_Api_Name__c=agent, AI_Agent_Tag_Definition_Id__c=q_def,
        Created_Days__c=created, Created_Time__c="12:00:00")
    scorers = bool(cfg.get("std_scorers"))
    std = {}   # scorer name -> (tag definition association key, {value: tag key})
    if scorers:
        for name, label, values in (("std_Deflection_Score", "Deflection Score", ["1", "2", "3", "4", "5"]),
                                    ("std_Escalation_Score", "Escalation Score", ["TRUE", "FALSE"]),
                                    ("std_Abandonment_Score", "Abandonment Score", ["TRUE", "FALSE"])):
            td_key, tda_key = _id(tag, "std_def", name), _id(tag, "std_tda", name)
            row("td", Name=name, External_ID__c=td_key, Developer_Name__c=name, Source_Tag_Reference__c=name, Name__c=label,
                Data_Type__c="Text", Source_Type__c="Standard", Description__c=f"Salesforce session scorer: {label}.",
                Created_Days__c=created, Created_Time__c="12:00:00")
            row("tda", Name=f"{agent} {label}"[:80], External_ID__c=tda_key, AI_Agent_Api_Name__c=agent,
                AI_Agent_Tag_Definition_Id__c=td_key, Created_Days__c=created, Created_Time__c="12:00:00")
            keys = {}
            for v in values:
                keys[v] = _id(tag, "std_tag", name, v)
                row("tag", Name=f"{label} {v}"[:80], External_ID__c=keys[v], AI_Agent_Tag_Definition_Id__c=td_key, Value__c=v,
                    Description__c=f"{label}: {v}", Is_Active__c="true", Created_Days__c=created, Created_Time__c="12:00:00")
            std[name] = (tda_key, keys)
    intent_tag = {}
    for a in cfg["archetypes"]:
        for it in a["intents"]:
            if it not in intent_tag:
                intent_tag[it] = _id(tag, "intent", it)
                row("tag", Name=it[:80], External_ID__c=intent_tag[it], AI_Agent_Tag_Definition_Id__c=aie, Value__c=it,
                    Description__c=f"Requests about {it.lower()}"[:255], Is_Active__c="true", Created_Days__c=created, Created_Time__c="12:00:00")

    days = int(cfg.get("days", 90))
    per_day = cfg.get("sessions_per_day", 4.5)
    trend = cfg.get("trend", {})        # bucket -> weight multiplier at the most recent day (1 at the oldest)
    summaries = []
    n = 0
    for back in range(days, 0, -1):    # start at 1 day back: today + an afternoon time can land in the future
        frac = 1 - (back - 1) / max(days - 1, 1)          # 0 oldest -> 1 newest
        weekday = (today - timedelta(days=back)).weekday()
        lam = per_day * (1 + cfg.get("volume_growth", 0.0) * frac) * (0.55 if weekday >= 5 else 1.0)
        k = max(0, int(rng.gauss(lam, lam ** 0.5)))
        weights = [a["weight"] * (1 + (trend.get(a["bucket"], 1.0) - 1) * frac) for a in cfg["archetypes"]]
        for _ in range(k):
            n += 1
            sid = _id(tag, "session", n)
            user = users[rng.randrange(len(users))]
            start = datetime.combine(today - timedelta(days=back), time(rng.randint(11, 23), rng.randint(0, 59), rng.randint(0, 59)))
            cur = start
            p_user, p_agent = _id(sid, "user"), _id(sid, "agent")
            trace = _id(sid, "trace")
            moments = rng.choices(cfg["archetypes"], weights=weights, k=rng.choices([1, 2, 3], weights=[62, 30, 8])[0])
            escalated = False
            prev_inter = "NOT_SET"
            minfo = []
            for mi, a in enumerate(moments):
                intent = rng.choice(a["intents"])
                score = rng.randint(a["score"][0], a["score"][1])
                pair = rng.choice(a["dialog"])
                m_start = cur
                inter_ids = []
                for ti, (u_text, a_text) in enumerate(pair["turns"]):
                    iid = _id(sid, "inter", mi, ti)
                    t_end = cur + timedelta(seconds=rng.randint(2, 4))
                    row("inter", Name=f"Turn {mi + 1}.{ti + 1}", External_ID__c=iid, AI_Agent_Session__c=sid, Ai_Agent_Interaction_Type__c="TURN",
                        Start_Days__c=-back, Start_Time__c=_hms(cur), End_Days__c=-back, End_Time__c=_hms(t_end),
                        Topic_API_Name__c=a["topic"], Session_Owner__c=owner, Session_Owner_Object__c="User", Individual__c="NOT_SET",
                        Previous_Interaction__c=prev_inter, Telemetry_Trace__c=trace, Telemetry_Trace_Span__c=_id(iid, "span"))
                    row("msg", Name="Input", External_ID__c=_id(iid, "in"), AI_Agent_Interaction__c=iid, AI_Agent_Session__c=sid,
                        AI_Agent_Session_Participant__c=p_user, AI_Agent_Interaction_Message_Type__c="Input",
                        Ai_Agent_Interaction_Msg_Content_Type__c="text/plain", Content__c=u_text, Message_Sent_Days__c=-back,
                        Message_Sent_Time__c=_hms(cur), Session_Owner__c=owner, Session_Owner_Object__c="User", Individual__c="NOT_SET",
                        Parent_Message__c="NOT_SET")
                    row("msg", Name="Output", External_ID__c=_id(iid, "out"), AI_Agent_Interaction__c=iid, AI_Agent_Session__c=sid,
                        AI_Agent_Session_Participant__c=p_agent, AI_Agent_Interaction_Message_Type__c="Output",
                        Ai_Agent_Interaction_Msg_Content_Type__c="text/plain", Content__c=a_text, Message_Sent_Days__c=-back,
                        Message_Sent_Time__c=_hms(t_end), Session_Owner__c=owner, Session_Owner_Object__c="User", Individual__c="NOT_SET",
                        Parent_Message__c=_id(iid, "in"))
                    steps = ([("TOPIC_STEP", a["topic"], "", f"Selected subagent {a['topic']}")] if ti == 0 else []) + \
                        [("LLM_STEP", "ReasoningStep", u_text[:200], a_text[:200])]
                    if pair.get("action") and ti == 0:
                        steps.append(("ACTION_STEP", pair["action"], '{"request": "' + intent + '"}', pair.get("action_out", "Completed")))
                    prev_step = "NOT_SET"
                    for si, (stype, sname, sin, sout) in enumerate(steps):
                        stid = _id(iid, "step", si)
                        row("step", Name=sname[:80], External_ID__c=stid, AI_Agent_Interaction__c=iid, Ai_Agent_Interaction_Step_Type__c=stype,
                            Name__c=sname, Input_Value__c=sin or "NOT_SET", Output_Value__c=sout, Start_Days__c=-back, Start_Time__c=_hms(cur),
                            End_Days__c=-back, End_Time__c=_hms(t_end), Telemetry_Trace_Span_Id__c=_id(iid, "span"), Previous_Step__c=prev_step)
                        prev_step = stid
                    inter_ids.append((iid, cur))
                    prev_inter = iid
                    gap = 15 + rng.randint(0, 60) if rng.random() < 0.7 else 90 + rng.randint(0, 210)
                    cur = t_end + timedelta(seconds=gap)
                if a.get("escalate", 0) and rng.random() < a["escalate"]:
                    escalated = True
                mid = _id(sid, "moment", mi)
                row("mom", Name=intent[:80], External_ID__c=mid, AI_Agent_Session__c=sid, AI_Agent_API_Name__c=agent,
                    AI_Agent_Version_API_Name__c=version, Request_Summary_Text__c=pair["request"], Response_Summary_Text__c=pair["response"],
                    Start_Days__c=-back, Start_Time__c=_hms(m_start), End_Days__c=-back, End_Time__c=_hms(cur))
                for iid, at in inter_ids:
                    row("mi", Name=f"{intent[:60]} turn", External_ID__c=iid, AI_Agent_Moment_Id__c=mid, Interaction_Id__c=iid,
                        Start_Days__c=-back, Start_Time__c=_hms(at))
                row("ta", Name=f"{intent[:60]} intent", External_ID__c=_id(mid, "ta_intent"), AI_Agent_Moment_Id__c=mid, AI_Agent_Session_Id__c=sid,
                    AI_Agent_Tag_Definition_Association_Id__c=tda_aie, AI_Agent_Tag_Id__c=intent_tag[intent],
                    Created_Days__c=-back, Created_Time__c=_hms(cur))
                row("ta", Name=f"{intent[:60]} quality {score}", External_ID__c=_id(mid, "ta_quality"), AI_Agent_Moment_Id__c=mid, AI_Agent_Session_Id__c=sid,
                    AI_Agent_Tag_Definition_Association_Id__c=tda_q, AI_Agent_Tag_Id__c=q_tags[str(score)],
                    Association_Reason__c=a["reasons"][min(len(a["reasons"]) - 1, max(0, score - a["score"][0]))][:600],
                    Created_Days__c=-back, Created_Time__c=_hms(cur))
                minfo.append({"intent": intent, "topic": a["topic"], "bucket": a["bucket"], "score": score})
            end_id = _id(sid, "end")
            row("inter", Name="Session end", External_ID__c=end_id, AI_Agent_Session__c=sid, Ai_Agent_Interaction_Type__c="SESSION_END",
                Start_Days__c=-back, Start_Time__c=_hms(cur), End_Days__c=-back, End_Time__c=_hms(cur), Topic_API_Name__c="NOT_SET",
                Session_Owner__c=owner, Session_Owner_Object__c="User", Individual__c="NOT_SET", Previous_Interaction__c=prev_inter,
                Telemetry_Trace__c=trace, Telemetry_Trace_Span__c=_id(end_id, "span"))
            end_name = "CLOSED_TRANSFERRED" if scorers and escalated else "SESSION_END"   # Service Agent Analytics' escalation
            row("step", Name=end_name, External_ID__c=_id(end_id, "step"), AI_Agent_Interaction__c=end_id, Ai_Agent_Interaction_Step_Type__c="SESSION_END",
                Name__c=end_name, Input_Value__c="NOT_SET", Output_Value__c="escalated" if escalated else "resolved",
                Start_Days__c=-back, Start_Time__c=_hms(cur), End_Days__c=-back, End_Time__c=_hms(cur),
                Telemetry_Trace_Span_Id__c=_id(end_id, "span"), Previous_Step__c="NOT_SET")
            end_gmt = (cur).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            row("sess", Name=f"Session {n}", External_ID__c=sid, AI_Agent_Channel_Type__c=cfg.get("channel_type", "SCRT2 - EmbeddedMessaging"),
                AI_Agent_Session_End_Type__c="escalated" if escalated else "resolved", Individual__c="NOT_SET",
                Previous_Session_Id__c="NOT_SET", Session_Owner_Object__c="NOT_SET", Variable__c="NOT_SET", Session_Owner__c=owner,
                Related_Messaging_Session__c=_id(sid, "messaging"), Start_Days__c=-back, Start_Time__c=_hms(start), End_Timestamp__c=end_gmt)
            for pid, role, obj, who in ((p_user, "USER", cfg.get("user_object", "User"), user), (p_agent, "AGENT", "GenAiPlannerDefinition", planner)):
                row("part", Name=role, External_ID__c=pid, AI_Agent_Session__c=sid, AI_Agent_Api_Name__c=agent,
                    AI_Agent_Version_Api_Name__c=version, AI_Agent_Type__c="EinsteinServiceAgent", AI_Agent_Session_Participant_Role__c=role,
                    Participant_Object__c=obj, Participant__c=who, Participant_Attribute__c="{}", Individual__c="NOT_SET",
                    Start_Days__c=-back, Start_Time__c=_hms(start), End_Timestamp__c=end_gmt)
            outcome = None
            if scorers:
                outcome = _score_session(std, sid, escalated, [m["score"] for m in minfo], cfg, row, -back, _hms(cur))
            summaries.append({"days_back": back, "escalated": escalated, "moments": minfo, "outcome": outcome,
                              "turns": sum(len(a["dialog"][0]["turns"]) for a in moments)})
    return summaries, T


def _score_session(std, sid, escalated, scores, cfg, row, day, at):
    """Salesforce's three session scorers for one session, from its escalation and its moments' quality: escalated ->
    escalation TRUE, deflection 1-2; else abandoned (more likely when quality is low) -> abandonment TRUE, deflection
    2-3; else deflection follows quality (4-5 for a good session). Returns the outcome for the story check."""
    srng = random.Random(f"std|{sid}")           # its own draws: the rest of the data doesn't change
    mean = sum(scores) / len(scores) if scores else 3
    if escalated:
        outcome, deflection = "escalated", srng.choice(["1", "2"])
    elif srng.random() < cfg.get("abandon_rate", 0.06) * (2.5 if mean < 3 else 1):
        outcome, deflection = "abandoned", srng.choice(["2", "3"])
    else:
        d = min(5, max(1, round(mean + srng.choice([-1, 0, 0, 1]))))
        outcome, deflection = ("deflected" if d > 3 else "unresolved"), str(d)
    for name, value in (("std_Deflection_Score", deflection), ("std_Escalation_Score", "TRUE" if escalated else "FALSE"),
                        ("std_Abandonment_Score", "TRUE" if outcome == "abandoned" else "FALSE")):
        tda_key, keys = std[name]
        row("ta", Name=f"{name} {value}"[:80], External_ID__c=_id(sid, "std_ta", name), AI_Agent_Session_Id__c=sid,
            AI_Agent_Tag_Definition_Association_Id__c=tda_key, AI_Agent_Tag_Id__c=keys[value],
            Created_Days__c=day, Created_Time__c=at)
    return outcome


def story(summaries, cfg):
    """The per-intent / per-subagent quality and escalation story, as the dashboards should show it."""
    from collections import defaultdict
    by_intent, by_topic = defaultdict(list), defaultdict(list)
    recent, early = [], []
    days = int(cfg.get("days", 90))
    for s in summaries:
        for m in s["moments"]:
            by_intent[m["intent"]].append(m["score"])
            by_topic[m["topic"]].append(m["score"])
            (recent if s["days_back"] <= 30 else early if s["days_back"] > days - 30 else []).append(m["score"])
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None
    esc = sum(s["escalated"] for s in summaries)
    outcomes = [s.get("outcome") for s in summaries if s.get("outcome")]
    rate = lambda o: round(outcomes.count(o) / len(outcomes), 3) if outcomes else None
    return {"sessions": len(summaries), "escalation_rate": round(esc / max(1, len(summaries)), 3),
            "deflection_rate": rate("deflected"), "abandonment_rate": rate("abandoned"),
            "quality_first_30_days": avg(early), "quality_last_30_days": avg(recent),
            "by_topic": sorted(((t, avg(v), len(v)) for t, v in by_topic.items()), key=lambda x: x[1]),
            "by_intent": sorted(((i, avg(v), len(v)) for i, v in by_intent.items()), key=lambda x: x[1])}
