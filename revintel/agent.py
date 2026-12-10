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

from revintel.config import C, DEMO_DIR, opt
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
    rep, lead = n["culprit"], n["leader"]
    q = [   # the talk track's order: the rep's day (rep), then the leader before the forecast call (lead)
        (f"{rep} — Leading signal", "Which of my open renewals have no next step?", [n["account"]]),
        (f"{rep} — The deal", f"What are the amount, stage, close date, competitor and last activity date of my open "
                               f"{n['account']} renewal?", [n["account"]]),
        (f"{rep} — Service risk", f"How many escalated cases does {n['account']} have?", []),
        (f"{rep} — Against peers", f"How does {n['account']} compare with similar accounts on products purchased and engagement?",
         [n["account"]]),
        (f"{rep} — Whitespace", f"Which of our products has {n['account']} not bought yet, and which do similar accounts buy most?", []),
        (f"{rep} — Under-penetrated", "Which of my accounts are most under-penetrated compared with their peers?", []),
        (f"{lead} — Pipeline", "What is my team's total open pipeline?", []),
        (f"{lead} — Bookings", "How much has my team closed won so far this year?", []),
        (f"{lead} — Where churn is worst", "Which of my teams has had the most renewal churn since January 2025?",
         [(rep, n["culprit_segment"])]),
        (f"{lead} — Why", f"Which products did {rep}'s customers drop at renewal, and how much churn did that cost?",
         [(n["churn_product"], n["churn_family"])]),
        (f"{lead} — Counter-trend", "Which rep on my team has the highest quota attainment this year?", [n["counter"]]),
        # "forecasts" makes Concierge project the metric forward (Commit -0.00, 2026-12-09); asking for the
        # pipeline split reads the current totals
        (f"{lead} — Forecast", "How much of my team's open pipeline closing this quarter is in Commit and how much is in Best Case?", []),
        (f"{lead} — Win rate", "Which rep on my team has the lowest win rate this year?", []),
    ]
    cp_path = os.path.join(DEMO_DIR, "out", "agent_model.json")
    streams = (json.load(open(cp_path)) if os.path.exists(cp_path) else {}).get("streams") or {}
    if "lifecycle" in streams:   # the deal-to-project lifecycle (revintel lifecycle) is in the model
        q += [(f"{rep} — Coming up", "What's coming up in the next 45 days?", [("Project", "Contract", "Proposal")]),
              (f"{rep} — Stale proposals", "Which of my proposals have been out more than 90 days?", ["Proposal"]),
              (f"{rep} — Quiet accounts", "Which of my accounts haven't been touched in 90 days?", [])]
    if opt("BUSINESS_UNITS", None):
        top = (opt("BUSINESS_UNITS", {}).get("units") or [""])[0]
        q.append((f"{lead} — Business unit", "What is my team's open pipeline by business unit?", [top]))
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


def _md(text, esc):
    """Concierge's markdown answer -> walkthrough HTML (bold, bullet lists, line breaks)."""
    import re
    out, items = [], []
    for line in text.splitlines():
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc(line.strip()))
        if re.match(r"^(-|\d+\.)\s", line.strip()):
            items.append(re.sub(r"^(-|\d+\.)\s+", "", s))
            continue
        if items:
            out.append("<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>"); items = []
        if s:
            out.append(f"<p>{s}</p>")
    if items:
        out.append("<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>")
    return "".join(out)


def walkthrough_section(esc):
    """The Concierge prompts section of the demo walkthrough: the questions with the answers `agent` captured.
    Empty when the model hasn't been built and asked yet."""
    cp_path = os.path.join(DEMO_DIR, "out", "agent_model.json")
    cp = json.load(open(cp_path)) if os.path.exists(cp_path) else {}
    sdm = (cp.get("sdm") or {}).get("apiName")
    res_path = os.path.join(DEMO_DIR, "out", f"agent_{sdm}.json") if sdm else ""
    if not sdm or not os.path.exists(res_path):
        return []
    res = json.load(open(res_path))
    ws = (cp.get("workspace") or {}).get("label")
    h = ["<h1>Tableau Next Concierge prompts</h1>",
         f"<p>The same story, asked in plain words of the <b>{esc(cp['sdm'].get('label', sdm))}</b> semantic model"
         + (f" (workspace <b>{esc(ws)}</b>)" if ws else "") +
         ": open it in Tableau Next and ask Concierge. Each step below shows the question to ask followed by the expected "
         f"Concierge response, captured on {esc(res.get('ran', ''))}. The model is refreshed by every <code>roll --apply</code>, "
         "so the numbers move with the demo; ask again after a roll to check them.</p>"]
    for r in res.get("results", []):
        flag = "" if r["verdict"] == "pass" else (
            f"<p><i>Check before the demo: this answer {'failed' if r['verdict'] == 'error' else 'missed ' + esc(', '.join(r['missing']))}.</i></p>")
        h.append(f"<h2>{esc(r['title'])}</h2><p><b>Ask:</b> “{esc(r['question'])}”</p>"
                 f"<p><b>Expected response:</b></p>{_md(r['answer'] or r.get('error') or '', esc)}{flag}")
    return h
