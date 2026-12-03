"""Ask the demo's Revenue Intelligence questions to Tableau Next Concierge and check the answers.

    python3 -m revintel <demo> agent [--sdm API] (default: the agent-model model, else ExtendedSalesInsights) [--profile key] [--only 1,4] [--list]

The questions follow the talk track: where renewals are worst (the culprit team), why (the churn product,
no next step), the featured deal, the counter-trend team, the forecast, then the account-intelligence
questions that need EAM's signals. Each question carries the names a right answer should mention, read from
the demo config and the org, so a run on any customer checks itself. Read-only: it asks Concierge through the
connection's Tableau Next MCP (`analyze_data`) and writes `out/agent_{sdm}.json`.
"""

import json
import os
import sys
import time

from revintel.config import C, DEMO_DIR
from revintel import apply as A

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _names():
    """The people, product and account the questions name, read from the config and the org."""
    segs = C.SEGMENTS
    culprit_seg = max(segs.values(), key=lambda s: s.get("mult", 0))
    counter_seg = min(segs.values(), key=lambda s: s.get("mult", 0))
    keys = {culprit_seg["owner"], counter_seg["owner"], C.SALES_LEADER}
    ids = {k: C.USERS[k] for k in keys if isinstance(C.USERS.get(k), str)}
    rows = A.query(f"SELECT Id, Name FROM User WHERE Id IN {A.ids_in(ids.values())}") if ids else []
    by_id = {r["Id"]: r["Name"] for r in rows}
    name = {k: by_id.get(v, k) for k, v in ids.items()}
    churn = C.PRODUCTS[C.CHURN_PRODUCT]
    feat_path = os.path.join(DEMO_DIR, "out", "featured.json")
    feat = json.load(open(feat_path)) if os.path.exists(feat_path) else {}
    return {
        "culprit": name.get(culprit_seg["owner"]), "culprit_segment": culprit_seg["label"],
        "counter": name.get(counter_seg["owner"]), "leader": name.get(C.SALES_LEADER),
        "churn_product": churn["label"], "churn_family": churn["family"],
        "account": feat.get("account"), "opp": feat.get("opp_name"),
    }


def questions(n):
    """(title, question, expected names: each entry is a string or a tuple of alternatives)."""
    q = [
        ("Opening — pipeline", "What is our total open pipeline?", []),
        ("Opening — bookings", "How much have we closed won so far this year?", []),
        ("Where — team", "Which team has had the most renewal churn since January 2025?",
         [(n["culprit"], n["culprit_segment"])]),
        ("Why — product", f"Which products did {n['culprit']}'s customers drop at renewal, and how much churn did that cost?",
         [(n["churn_product"], n["churn_family"])]),
        ("Leading signal", f"Which of {n['culprit']}'s open renewals have no next step?", [n["account"]]),
        ("Featured deal", f"What are the amount, stage, close date, competitor and last activity date of the {n['opp']} opportunity?",
         [n["account"]]),
        ("Service risk", f"How many escalated cases does {n['account']} have?", []),
        ("Account intelligence", f"How does {n['account']} compare with similar accounts on products purchased and engagement?",
         [n["account"]]),
        ("Whitespace", f"Which of our products has {n['account']} not bought yet, and which do similar accounts buy most?", []),
        ("Under-penetrated", f"Which of {n['culprit']}'s accounts are most under-penetrated compared with their peers?", []),
        ("Counter-trend", "Which rep has the highest quota attainment this year?", [n["counter"]]),
        ("Forecast", f"What are the commit and best case forecasts for {n['leader']}'s team this quarter?", []),
        ("Win rate", "Which rep has the lowest win rate this year?", []),
    ]
    # A name the demo doesn't have (no featured deal yet) is dropped from the check, not the question
    return [(t, ask, [e for e in exp if e and (not isinstance(e, tuple) or all(e))]) for t, ask, exp in q]


def _profile_for_org():
    """The AIO connection whose login URL is this org's My Domain."""
    from connections import load_config
    info = A.sf("org", "display")
    url = (info.get("instanceUrl") or "").rstrip("/")
    raw = json.load(open(os.path.join(ROOT, "config.json")))
    for key, p in (raw.get("profiles") or {}).items():
        sf = p.get("salesforce", p) if isinstance(p, dict) else {}
        if isinstance(sf, dict) and (sf.get("sf_login_url") or "").rstrip("/") == url and sf.get("mcp_client_id"):
            return key, load_config(profile_key=key)
    raise SystemExit(f"No AIO connection with Tableau Next MCP for {url}. Add one in the Web UI Setup, "
                     f"or pass --profile <key>.")


# Concierge answering without an answer: a refusal, a question back, or a value it couldn't name
NON_ANSWERS = ("i can't", "i cannot", "isn't supported", "is not supported", "i need to know", "please clarify",
               "please specify", "not specified in the data", "not included", "failed to generate", "there are no ", "no data")


def _check(answer, expected):
    low = answer.lower()
    missing = [f'non-answer ("{p.strip()}")' for p in NON_ANSWERS if p in low][:1]
    for e in expected:
        alts = e if isinstance(e, tuple) else (e,)
        if not any(a.lower() in low for a in alts):
            missing.append(" / ".join(alts))
    return missing


def run(sdm=None, profile=None, only=None, list_only=False):
    if not sdm:   # the model `agent-model --apply` built, else the org's Sales Insights model
        cp = os.path.join(DEMO_DIR, "out", "agent_model.json")
        sdm = ((json.load(open(cp)) if os.path.exists(cp) else {}).get("sdm") or {}).get("apiName") or "ExtendedSalesInsights"
    n = _names()
    qs = questions(n)
    if list_only:
        for i, (t, ask, exp) in enumerate(qs, 1):
            print(f"{i}. {t}: {ask}" + (f"   [expects {', '.join(' / '.join(e) if isinstance(e, tuple) else e for e in exp)}]" if exp else ""))
        return
    sys.path.insert(0, os.path.join(ROOT, "web-ui"))
    sys.path.insert(0, ROOT)
    if profile:
        from connections import load_config
        config = load_config(profile_key=profile)
    else:
        profile, config = _profile_for_org()
    from mcp_client import MCPClient
    from builder import _concierge_answer
    mcp = MCPClient(config)
    mcp.authenticate()
    mcp.initialize()
    print(f"Concierge on {sdm} ({profile}), {len(qs)} questions")

    results = []
    for i, (title, ask, exp) in enumerate(qs, 1):
        if only and i not in only:
            continue
        t0 = time.time()
        try:
            answer = _concierge_answer(mcp.call_tool("analyze_data", {
                "utterance": ask, "targetEntityType": "sdm", "targetEntityIdOrApiName": sdm}))
            ok, err = True, None
        except Exception as e:
            answer, ok, err = "", False, str(e)[:500]
        missing = _check(answer, exp) if ok else []
        verdict = "error" if not ok else ("pass" if not missing else "miss")
        results.append({"n": i, "title": title, "question": ask, "expects": [list(e) if isinstance(e, tuple) else e for e in exp],
                        "verdict": verdict, "missing": missing, "answer": answer, "error": err,
                        "seconds": round(time.time() - t0, 1)})
        print(f"\n[{i}] {title} — {verdict.upper()}{' (missing ' + ', '.join(missing) + ')' if missing else ''}"
              f" {results[-1]['seconds']}s\nQ: {ask}\nA: {(answer or err)[:900]}")

    out = os.path.join(DEMO_DIR, "out", f"agent_{sdm}.json")
    if only and os.path.exists(out):   # --only re-asks some questions: keep the earlier answers to the others
        kept = {r["n"]: r for r in json.load(open(out)).get("results", []) if r["n"] not in only}
        results = sorted(list(kept.values()) + results, key=lambda r: r["n"])
    json.dump({"sdm": sdm, "profile": profile, "names": n, "ran": time.strftime("%Y-%m-%d %H:%M"),
               "results": results}, open(out, "w"), indent=2)
    tally = {v: sum(r["verdict"] == v for r in results) for v in ("pass", "miss", "error")}
    print(f"\n{tally['pass']} pass, {tally['miss']} miss, {tally['error']} error. Saved {out}")
