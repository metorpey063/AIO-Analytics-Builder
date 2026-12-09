"""
The customer's agent and its story: Claude drafts a small service agent (its subagents) and the sessions it handles
from the customer research (and an existing AIO demo's story, when there is one); AIO checks the draft, writes it as
an Agent Script bundle, publishes and activates it, and saves the story as the demo's obs_config.json.

    python3 -m agentanalytics demos/{slug} draft --customer "Acme Bank" --use-case "card servicing" \\
        --agent-name "Acme Support Agent" --problem "card disputes escalate and quality is falling" \\
        [--industry Banking] [--from-demo other_slug] [--research quick|detailed|none] [--feedback "..."]
    python3 -m agentanalytics demos/{slug} agent      # publish + activate the drafted agent (the org in obs_config)

Writes demos/{slug}/agent_spec.json (the agent) and obs_config.json (the story agentobs loads: archetypes, trend).
The check runs the story through the generator, so the subagent the story names as the problem is the one the
dashboards show worst.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
FIXED = {"escalation", "off_topic", "ambiguous_question"}   # always in the agent (assets/agent_tail.agent)
TEMPLATE = "SvcCopilotTmpl__AgentforceServiceAgent"

SYSTEM = """You design a realistic Agentforce service agent and the conversations it has, for a sales demo of
Salesforce's Agent Analytics dashboards (deflection, escalation, abandonment, quality by subagent and intent).
Write for the named customer: their products, their customers' real requests, their vocabulary. No people's names.

Return ONLY a JSON object:
{
 "agent": {
   "label": "the agent's name as the customer would show it",
   "api_name": "Letters_Digits_Underscores, starts with a letter, max 40, no double underscore, no trailing underscore",
   "description": "one or two sentences: who it serves and what it handles",
   "welcome": "its first message",
   "subagents": [   // 4 to 6, the customer's real request areas. NOT escalation/off_topic/ambiguous_question (always added)
     {"name": "snake_case_api_name", "label": "Label", "description": "what requests it handles",
      "instructions": "one or two sentences of how it helps"}]
 },
 "story": {"summary": "2-3 sentences: what the dashboards show and why",
           "problem_subagent": "the subagent name that is clearly worst",
           "problem_intents": ["the intents that fail"]},
 "trend": {"<bucket>": 1.5},   // buckets whose share grows toward today (1 = flat); the problem bucket should grow
 "archetypes": [   // 7 to 10. Each is a kind of session.
   {"topic": "a subagent name, or off_topic", "bucket": "short_key", "weight": 3-25,
    "score": [lo, hi],      // quality 1-5. Healthy work 4-5; the problem 1-2; a moderate weak spot 2-3
    "escalate": 0.0-0.8,    // chance the session escalates to a human (the problem ones high, healthy ones ~0.02)
    "intents": ["1-3 short intent names, Title case"],
    "reasons": ["1-3 one-sentence quality reasons, worst first"],
    "dialog": [{"turns": [["customer message", "agent reply"], ...1-3 turns],
                "action": "OptionalActionName", "action_out": "what the action returned",
                "request": "one-line summary of what the customer asked", "response": "one-line summary of the outcome"}]}
 ]
}
Rules: exactly one problem subagent; it has the lowest scores and the highest escalation. At least 4 healthy
archetypes (score [4,5]). Include one off_topic archetype (weight 2-4, score [2,3]). Every archetype's topic is one of
your subagents or off_topic. Make the turns sound like real customers of this company."""


def _context(customer, industry, use_case, from_demo, research):
    parts = []
    if from_demo:
        cp_path = os.path.join(ROOT, "demos", from_demo, f"{from_demo}_checkpoint.json")
        if os.path.exists(cp_path):
            s = (json.load(open(cp_path)).get("story_config") or {})
            keep = {k: s.get(k) for k in ("company", "story_summary", "root_cause", "signal_description", "signal_plan",
                                          "dimensions", "dimension_values") if s.get(k)}
            if keep:
                parts.append("THE CUSTOMER'S EXISTING AIO DEMO (stay consistent with it: same problem, segments, "
                             "vocabulary):\n" + json.dumps(keep, indent=1)[:6000])
        svc = os.path.join(ROOT, "demos", from_demo, "service_config.json")
        if os.path.exists(svc):
            parts.append("ITS SERVICE INSIGHTS STORY:\n" + open(svc).read()[:3000])
    if research != "none":
        try:
            sys.path.insert(0, os.path.join(ROOT, "web-ui"))
            from researcher import research_company, format_research_for_prompt
            parts.append(format_research_for_prompt(research_company(customer, industry, use_case, depth=research)))
        except Exception as e:   # research is context, never a blocker
            parts.append(f"(No web research: {str(e)[:120]})")
    return "\n\n".join(p for p in parts if p)


def _json(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("Claude's reply had no JSON object")
    return json.loads(m.group(0))


def problems(spec):
    """What's wrong with a draft (empty list = usable)."""
    out = []
    a = spec.get("agent") or {}
    api = a.get("api_name") or ""
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{2,39}", api) or "__" in api or api.endswith("_"):
        out.append(f"agent.api_name {api!r}: letters, digits and single underscores, starts with a letter, max 40")
    subs = a.get("subagents") or []
    names = [x.get("name") for x in subs]
    if not 4 <= len(subs) <= 6:
        out.append(f"{len(subs)} subagents: give 4 to 6")
    for n in names:
        if not n or not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", n) or n in FIXED:
            out.append(f"subagent name {n!r}: snake_case, and not escalation/off_topic/ambiguous_question")
    if len(set(names)) != len(names):
        out.append("subagent names repeat")
    for x in subs:
        for k in ("label", "description", "instructions"):
            if not x.get(k):
                out.append(f"subagent {x.get('name')}: no {k}")
    arch = spec.get("archetypes") or []
    if not 7 <= len(arch) <= 10:
        out.append(f"{len(arch)} archetypes: give 7 to 10")
    for i, x in enumerate(arch):
        tag = f"archetype {i + 1} ({x.get('topic')})"
        if x.get("topic") not in set(names) | {"off_topic"}:
            out.append(f"{tag}: topic isn't one of the subagents")
        sc = x.get("score") or []
        if len(sc) != 2 or not all(isinstance(v, int) and 1 <= v <= 5 for v in sc) or sc[0] > sc[1]:
            out.append(f"{tag}: score must be [lo, hi] within 1-5")
        if not (isinstance(x.get("weight"), (int, float)) and x["weight"] > 0):
            out.append(f"{tag}: weight must be positive")
        if not (isinstance(x.get("escalate"), (int, float)) and 0 <= x["escalate"] <= 1):
            out.append(f"{tag}: escalate must be 0-1")
        if not x.get("intents") or not x.get("reasons") or not x.get("bucket"):
            out.append(f"{tag}: needs intents, reasons and a bucket")
        for d in x.get("dialog") or [{}]:
            turns = d.get("turns") or []
            if not 1 <= len(turns) <= 3 or not all(isinstance(t, list) and len(t) == 2 and all(t) for t in turns):
                out.append(f"{tag}: each dialog needs 1-3 [customer, agent] turns")
            if not d.get("request") or not d.get("response"):
                out.append(f"{tag}: each dialog needs request and response")
    if not any(x.get("topic") == "off_topic" for x in arch):
        out.append("no off_topic archetype")
    if sum(1 for x in arch if (x.get("score") or [0])[0] >= 4) < 4:
        out.append("fewer than 4 healthy archetypes (score [4,5])")
    prob = (spec.get("story") or {}).get("problem_subagent")
    if prob not in names:
        out.append(f"story.problem_subagent {prob!r} isn't one of the subagents")
    elif not out:
        out += _story_problems(spec, prob)
    buckets = {x.get("bucket") for x in arch}
    for k in (spec.get("trend") or {}):
        if k not in buckets:
            out.append(f"trend bucket {k!r} isn't an archetype bucket")
    return out


def _story_problems(spec, prob):
    """Run the draft through the generator: the problem subagent must come out worst, with real escalations."""
    sys.path.insert(0, ROOT)
    from agentobs import generate as G
    cfg = {"demo_tag": "CHECK", "agent_api": spec["agent"]["api_name"], "archetypes": spec["archetypes"],
           "trend": spec.get("trend") or {}, "days": 90, "sessions_per_day": 4.5, "seed": 7, "std_scorers": True}
    facts = {"planner_id": "0Pp000000000000", "user_ids": ["005000000000000"], "quality_def": "q",
             "quality_tags": {str(i): f"q{i}" for i in range(1, 6)}}
    summaries, _ = G.generate(cfg, facts)
    st = G.story(summaries, cfg)
    by_topic = [t for t in st["by_topic"] if t[0] != "off_topic"]
    out = []
    if not by_topic or by_topic[0][0] != prob:
        out.append(f"the generated data shows {by_topic[0][0] if by_topic else 'nothing'} as the worst subagent, not "
                   f"{prob}: give {prob} lower scores, or the healthy subagents higher ones")
    if not 0.08 <= st["escalation_rate"] <= 0.4:
        out.append(f"overall escalation comes out {st['escalation_rate']:.0%}: aim for 10-35%")
    return out


def draft(demo_dir, customer, use_case, agent_name, problem, industry="", from_demo=None, research="quick",
          feedback=None, progress=print):
    sys.path.insert(0, ROOT)
    from revintel import llm
    spec_path = os.path.join(demo_dir, "agent_spec.json")
    progress("Gathering the customer context...")
    ctx = _context(customer, industry, use_case, from_demo, research)
    ask = (f"CUSTOMER: {customer}\nINDUSTRY: {industry or '(work it out)'}\nUSE CASE: {use_case}\n"
           f"AGENT NAME: {agent_name}\nTHE PROBLEM THE DEMO SHOWS: {problem}\n\n{ctx}")
    if feedback and os.path.exists(spec_path):
        ask += f"\n\nREVISE THIS DRAFT:\n{open(spec_path).read()}\n\nTHE SE'S CHANGES: {feedback}"
    progress("Claude is drafting the agent and its story...")
    spec = _json(llm.call(SYSTEM, ask, effort="medium", max_tokens=32000))
    issues = problems(spec)
    if issues:
        progress(f"Fixing the draft: {'; '.join(issues)[:300]}")
        spec = _json(llm.call(SYSTEM, ask + "\n\nYOUR DRAFT:\n" + json.dumps(spec) + "\n\nFIX THESE AND RETURN THE WHOLE "
                              "JSON AGAIN:\n- " + "\n- ".join(issues), effort="medium", max_tokens=32000))
        issues = problems(spec)
        if issues:
            json.dump(spec, open(spec_path + ".rejected", "w"), indent=1)
            raise SystemExit("The draft still has problems:\n- " + "\n- ".join(issues))
    spec["agent"]["label"] = agent_name or spec["agent"]["label"]
    spec["inputs"] = {"customer": customer, "industry": industry, "use_case": use_case, "agent_name": agent_name,
                      "problem": problem, "from_demo": from_demo}
    os.makedirs(demo_dir, exist_ok=True)
    json.dump(spec, open(spec_path, "w"), indent=1)
    cfg_path = os.path.join(demo_dir, "obs_config.json")
    cfg = json.load(open(cfg_path)) if os.path.exists(cfg_path) else {}
    tag = "AIO_AA_" + re.sub(r"[^A-Z0-9]", "", spec["agent"]["api_name"].upper())[:20]
    cfg.update(customer=customer, agent_api=spec["agent"]["api_name"], archetypes=spec["archetypes"],
               trend=spec.get("trend") or {}, demo_tag=cfg.get("demo_tag") or tag)
    for k, v in (("channel_type", "SCRT2 - EmbeddedMessaging"), ("days", 90), ("sessions_per_day", 4.5),
                 ("volume_growth", 0.4), ("seed", 7)):
        cfg.setdefault(k, v)
    json.dump(cfg, open(cfg_path, "w"), indent=1)
    st = spec["story"]
    progress(f"Drafted {spec['agent']['label']} ({spec['agent']['api_name']}): "
             f"{', '.join(s['label'] for s in spec['agent']['subagents'])}. Problem: {st['problem_subagent']}.")
    return spec


# ── the agent in the org ────────────────────────────────────────────────────

def _q(s):
    return str(s).replace("\\", " ").replace('"', "'").replace("\n", " ").strip()


def agent_script(spec, agent_user):
    a = spec["agent"]
    subs = a["subagents"]
    lines = ["system:", '    instructions: "You are an AI Agent."', "    messages:", f'        welcome: "{_q(a["welcome"])}"',
             '        error: "Sorry, it looks like something has gone wrong."', "", "config:",
             f'    agent_label: "{_q(a["label"])}"', f'    agent_template: "{TEMPLATE}"', f'    developer_name: "{a["api_name"]}"',
             f'    description: "{_q(a["description"])}"', f'    default_agent_user: "{agent_user}"', ""]
    lines.append(open(os.path.join(ASSETS, "agent_vars.agent")).read().rstrip("\n"))
    lines += ["", "start_agent agent_router:", '    label: "Agent Router"',
              '    description: "Welcome the user and determine the appropriate subagent based on user input"', "",
              "    reasoning:", "        instructions: ->",
              "            | Select the tool that best matches the user's message and conversation history. If it's unclear, make your best guess.",
              "        actions:"]
    lines += [f"            go_to_{n}: @utils.transition to @subagent.{n}" for n in [s["name"] for s in subs] + sorted(FIXED)]
    lines.append("")
    for s in subs:
        lines += ["", f"subagent {s['name']}:", f'    label: "{_q(s["label"])}"', f'    description: "{_q(s["description"])}"', "",
                  "    reasoning:", "        instructions: ->", f"            | {_q(s['instructions'])}"]
    lines += ["", ""]
    return "\n".join(lines) + open(os.path.join(ASSETS, "agent_tail.agent")).read()


def _sf(args, cwd, alias):
    r = subprocess.run(["sf", *args, "-o", alias, "--json"], cwd=cwd, capture_output=True, text=True, timeout=1800)
    sys.path.insert(0, ROOT)
    from org_bootstrap import cli_body
    body = cli_body(r) or {}
    if body.get("status") != 0:
        raise SystemExit(f"sf {' '.join(args[:3])}: {body.get('message') or (r.stderr or r.stdout)[:500]}")
    return body.get("result") or {}


def _agent_user(alias):
    r = _sf(["data", "query", "-q", "SELECT Username FROM User WHERE IsActive = true AND Profile.Name = 'Einstein Agent User' "
             "ORDER BY CreatedDate LIMIT 1"], None, alias)
    rec = r.get("records") or []
    if not rec:
        raise SystemExit("No active Einstein Agent User in this org: Agentforce Service Agent setup creates one "
                         "(Setup > Agents > New Agent once), or the Q Branch Agentforce option does.")
    return rec[0]["Username"]


def publish(demo_dir, alias):
    """Write the drafted agent as an Agent Script bundle, publish it and activate it (a new version when it exists)."""
    spec = json.load(open(os.path.join(demo_dir, "agent_spec.json")))
    api = spec["agent"]["api_name"]
    user = _agent_user(alias)
    d = tempfile.mkdtemp(prefix="aio_aa_agent_")
    try:
        json.dump({"packageDirectories": [{"path": "force-app", "default": True}], "sourceApiVersion": "66.0"},
                  open(os.path.join(d, "sfdx-project.json"), "w"))
        b = os.path.join(d, "force-app", "main", "default", "aiAuthoringBundles", api)
        os.makedirs(b)
        open(os.path.join(b, f"{api}.agent"), "w").write(agent_script(spec, user))
        open(os.path.join(b, f"{api}.bundle-meta.xml"), "w").write(
            '<?xml version="1.0" encoding="UTF-8"?>\n<AiAuthoringBundle xmlns="http://soap.sforce.com/2006/04/metadata">\n'
            "    <bundleType>AGENT</bundleType>\n</AiAuthoringBundle>\n")
        shutil.copy(os.path.join(b, f"{api}.agent"), os.path.join(demo_dir, f"{api}.agent"))   # kept with the demo
        print(f"  publishing {spec['agent']['label']} ({api})...")
        _sf(["agent", "publish", "authoring-bundle", "-n", api], d, alias)
        r = _sf(["agent", "activate", "-n", api], d, alias)
        print(f"  {api} active (version {r.get('version')})")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return api
