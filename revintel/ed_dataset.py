"""Einstein Discovery training data for a win-likelihood model on the Opportunity record.

    python3 -m revintel <demo> ed-dataset [--rows 3500] [--seed 11]   # write the CSVs + data dictionary, print the signal check
    python3 -m revintel <demo> ed-dataset --check                      # only re-check the signal in an existing training file
    python3 -m revintel <demo> ed-dataset --load                       # load both files into CRM Analytics as datasets (writes to the org)

Writes to <demo>/out/ed/:
  opportunity_win_training.csv   closed opportunities (IsWon is the outcome) for Einstein Discovery to learn from
  opportunity_win_to_score.csv   the demo org's open opportunities, same columns, IsWon empty (Demo_External_ID__c and
                                 Opportunity Id match them to the records): the values to write onto those deals
  data_dictionary.md             every column: the Opportunity field it maps to (or the new field to create), and
                                 which columns must be left out of the model because they would leak the outcome

The outcome follows a known logistic model, so the model Einstein Discovery builds recovers the story in the
embedded panel: a named competitor (Dopple Ganger Inc. the hardest) without the deal compete team engaged, an
expired quote, no decision-maker meeting and an unconfirmed timeline pull the likelihood down; an engaged compete
team, a confirmed timeline, a decision-maker meeting and strong win history at the account push it up. Account
wins in the past year is computed from the generated history in close-date order, so it is real, not drawn.
`check` fits a logistic regression to the file and prints the AUC and the strongest predictors.

`--load` puts the training file in CRM Analytics, in AIO's own app (AIO Account Insights), as the dataset
`Opportunity_Win_Training`, ready for an Einstein Discovery story (outcome `Is_Won`, maximize; leave out the columns the data
dictionary marks). It is one flat table, so no recipe join is needed. A new dataset in its own app: nothing the Revenue
Intelligence apps read is touched. Loading again overwrites it. The open deals aren't loaded: a deployed model scores the
org's own Opportunity records, so what it needs is the fields on the Opportunity (`ed-fields`).
"""

import csv
import json
import math
import os
import random
from collections import defaultdict
from datetime import date, datetime, timedelta

import numpy as np

from revintel.config import C, OUT
from revintel import apply as A

ED_DIR = os.path.join(OUT, "ed")
COMPETITORS = ["Dopple Ganger Inc.", "PoleVision Analytics", "GridSight Systems", "Keystone Asset Software"]
QUOTE_STATUS = ["None", "Draft", "Presented", "Accepted", "Expired"]
TYPES = {"Existing Business": 0.40, "Add-On Business": 0.22, "New Business": 0.30, "Services": 0.08}
LEADS = ["Referral", "Partner", "Inbound Call", "Website", "Marketing Event", "Social Media", "Cold Call"]
STATES = ["TX", "OK", "KS", "NE", "IA", "MN", "WI", "MO", "AR", "LA", "MS", "AL", "GA", "TN", "KY", "VA", "NC", "SC", "OH", "IN", "MI", "ND", "SD", "MT", "WY", "CO", "NM", "AZ", "WA", "OR", "ID"]
STEMS = ["Prairie", "Cedar", "Blue Ridge", "Lone Star", "Red Cedar", "Big Sky", "Piney Woods", "Black River", "Gulf Plains",
         "Sandhills", "Timber Creek", "Cypress", "Rolling Hills", "High Desert", "Clear Lake", "Mesa", "Delta", "Bluestem",
         "Granite", "Willow", "Harvest", "Ridgeline", "Salt Fork", "Iron Range", "Coastal", "Summit"]
SUFFIX = ["Electric Cooperative", "Power & Light", "Rural Electric Membership Corp.", "Municipal Utilities", "Public Power District",
          "Electric Membership Corp.", "Power Cooperative"]

# The model the outcome is drawn from (logit). Kept in one place so the data dictionary can state it.
BASE = {
    "type": {"Existing Business": 0.55, "Add-On Business": 0.25, "New Business": -0.35, "Services": 0.0},
    "lead": {"Referral": 0.35, "Partner": 0.25, "Inbound Call": 0.10, "Website": 0.0, "Marketing Event": -0.05,
             "Social Media": -0.15, "Cold Call": -0.35},
    "competitor": {"None": 0.0, "Dopple Ganger Inc.": -0.55, "PoleVision Analytics": -0.25, "GridSight Systems": -0.20,
                   "Keystone Asset Software": -0.10},
    "quote": {"None": -0.20, "Draft": -0.10, "Presented": 0.30, "Accepted": 1.30, "Expired": -0.95},
}
COLUMNS = [
    "Opportunity ID", "Demo External ID", "Opportunity Name", "Account Name", "Account State", "Account Employees",
    "Opportunity Type", "Lead Source", "Amount", "Created Date", "Close Date", "Product Count", "Competitor",
    "Compete Team Engaged", "Quote Status", "Decision Maker Met", "Executive Meeting", "Interactive Demo",
    "Timeline Confirmed", "Project Budgeted", "ROI Analysis Complete", "Contract Terms", "Discount Percent",
    "Push Count", "Account Wins Past Year", "Activities Last 30 Days", "Days Since Last Activity",
    "Stage Name", "Reason Lost", "Is Won"]


def _sig(x):
    return 1 / (1 + math.exp(-x))


def _pick(rng, weights):
    r, acc = rng.random() * sum(weights.values()), 0.0
    for k, w in weights.items():
        acc += w
        if r <= acc:
            return k
    return k


def _accounts(rng):
    """The demo's own accounts plus generated utilities, each with a size that scales its deals."""
    out = []
    try:
        import json
        for a in json.load(open(os.path.join(OUT, "plan.json")))["accounts"]:
            out.append({"name": a["Name"], "state": a.get("BillingState") or rng.choice(STATES),
                        "employees": int(a.get("NumberOfEmployees") or rng.randint(60, 2500))})
    except (OSError, ValueError, KeyError):
        pass
    seen = {a["name"] for a in out}
    while len(out) < 250:
        n = f"{rng.choice(STEMS)} {rng.choice(SUFFIX)}"
        if n in seen:
            continue
        seen.add(n)
        out.append({"name": n, "state": rng.choice(STATES), "employees": int(math.exp(rng.gauss(5.6, 1.0)))})
    for a in out:
        a["scale"] = max(0.25, min(4.0, a["employees"] / 400))
    return out


def _features(rng, acct, wins, close):
    """One opportunity's drivers. `eng` is a hidden 'how engaged is the team' that makes related activities go together."""
    eng = rng.gauss(0, 1)
    f = {"type": _pick(rng, TYPES), "lead": rng.choice(LEADS)}
    f["competitor"] = "None" if rng.random() < 0.42 else _pick(rng, {"Dopple Ganger Inc.": 0.34, "PoleVision Analytics": 0.26,
                                                                    "GridSight Systems": 0.24, "Keystone Asset Software": 0.16})
    present = f["competitor"] != "None"
    f["compete_team"] = present and rng.random() < _sig(-0.2 + 0.7 * eng)
    f["decision_maker"] = rng.random() < _sig(0.1 + 0.8 * eng)
    f["exec"] = rng.random() < _sig(-0.7 + 0.7 * eng)
    f["demo"] = rng.random() < _sig(-0.1 + 0.6 * eng)
    f["timeline"] = rng.random() < _sig(0.0 + 0.8 * eng)
    f["budgeted"] = rng.random() < _sig(0.2 + 0.4 * eng)
    f["roi"] = rng.random() < _sig(-0.4 + 0.5 * eng)
    f["quote"] = _pick(rng, {"None": 0.16, "Draft": 0.14, "Presented": 0.30, "Accepted": 0.18, "Expired": 0.22}) \
        if rng.random() < 0.9 else "None"
    f["terms"] = "Non-Standard" if rng.random() < 0.22 else "Standard"
    f["discount"] = max(0, min(30, round(rng.gauss(9 + 2 * eng, 6))))
    f["pushes"] = min(4, int(max(0, rng.gauss(0.8 - 0.5 * eng, 1.0))))
    f["acts30"] = max(0, int(rng.gauss(6 + 2.5 * eng, 3)))
    f["since"] = max(0, int(rng.expovariate(1 / max(2, 12 - 4 * eng))))
    f["amount"] = int(round(math.exp(rng.gauss(math.log(190000 * acct["scale"] ** 0.6), 0.75)), -2))
    f["products"] = rng.choice([1, 1, 2, 2, 3])
    f["wins"] = wins
    return f


def _logit(f, base):
    present = f["competitor"] != "None"
    z = base + BASE["type"][f["type"]] + BASE["lead"][f["lead"]] + BASE["competitor"][f["competitor"]] + BASE["quote"][f["quote"]]
    if present:   # the deal compete team matters when there is someone to compete with, and most against the strongest rival
        if f["compete_team"]:
            z += 0.65
        else:
            z += -0.90 if f["competitor"] == "Dopple Ganger Inc." else -0.30
    z += 0.75 * f["decision_maker"] + 0.45 * f["exec"] + 0.40 * f["demo"] + 0.55 * f["timeline"]
    z += 0.50 * f["budgeted"] + 0.35 * f["roi"] - 0.30 * (f["terms"] == "Non-Standard")
    z += 0.04 * min(f["discount"], 20) - 0.40 * f["pushes"] - 0.25 * (math.log(max(f["amount"], 1000)) - math.log(250000))
    z += max(-0.3, min(1.0, 0.30 * (f["wins"] - 1)))
    z += 0.06 * min(f["acts30"], 12) - 0.03 * min(f["since"], 45)
    return z


def _name(rng, acct, f, close):
    kind = {"Existing Business": "Renewal", "Add-On Business": "Add-On", "New Business": "New Business", "Services": "Services"}[f["type"]]
    return f"{acct['name']} – {kind} {close:%b %Y}"


def _row(i, acct, f, created, close, won, ext="", oid=""):
    return {"Opportunity ID": oid or f"ED-{i:06d}", "Demo External ID": ext, "Opportunity Name": _name(None, acct, f, close),
            "Account Name": acct["name"], "Account State": acct["state"], "Account Employees": acct["employees"],
            "Opportunity Type": f["type"], "Lead Source": f["lead"], "Amount": f["amount"], "Created Date": created.isoformat(),
            "Close Date": close.isoformat(), "Product Count": f["products"], "Competitor": f["competitor"],
            "Compete Team Engaged": str(bool(f["compete_team"])).lower(), "Quote Status": f["quote"],
            "Decision Maker Met": str(bool(f["decision_maker"])).lower(), "Executive Meeting": str(bool(f["exec"])).lower(),
            "Interactive Demo": str(bool(f["demo"])).lower(), "Timeline Confirmed": str(bool(f["timeline"])).lower(),
            "Project Budgeted": str(bool(f["budgeted"])).lower(), "ROI Analysis Complete": str(bool(f["roi"])).lower(),
            "Contract Terms": f["terms"], "Discount Percent": f["discount"], "Push Count": f["pushes"],
            "Account Wins Past Year": f["wins"], "Activities Last 30 Days": f["acts30"], "Days Since Last Activity": f["since"],
            "Stage Name": "" if won is None else ("Closed Won" if won else "Closed Lost"),
            "Reason Lost": "", "Is Won": "" if won is None else str(bool(won)).lower()}


def _reason_lost(rng, f):
    if f["competitor"] != "None" and rng.random() < 0.55:
        return "Competitor"
    if f["quote"] == "Expired" and rng.random() < 0.4:
        return "No Decision"
    return rng.choice(["Price", "Product Issues", "Relationship", "No Decision", "Other"])


def generate_training(rows=3500, seed=11):
    rng = random.Random(seed)
    accts = _accounts(rng)
    end = date.today()
    start = end - timedelta(days=3 * 365)
    # close dates spread over three years, processed in order so "wins in the past year" is real
    events = sorted(((start + timedelta(days=rng.randint(0, (end - start).days - 1)), rng.choice(accts)) for _ in range(rows)),
                    key=lambda e: e[0])
    base = -0.6
    for _ in range(2):   # calibrate the intercept to a ~46% win rate (the history feeds back through account wins, so iterate)
        won_dates = defaultdict(list)
        r2 = random.Random(seed + 1)
        wins_n = 0
        for close, acct in events:
            wins = sum(1 for d in won_dates[acct["name"]] if 0 < (close - d).days <= 365)
            f = _features(r2, acct, wins, close)
            won = r2.random() < _sig(_logit(f, base) + r2.gauss(0, 0.55))
            if won:
                won_dates[acct["name"]].append(close)
                wins_n += 1
        rate = wins_n / len(events)
        base += math.log((0.46 / 0.54) / (rate / (1 - rate)))
    won_dates = defaultdict(list)
    out = []
    for i, (close, acct) in enumerate(events, 1):
        wins = sum(1 for d in won_dates[acct["name"]] if 0 < (close - d).days <= 365)
        f = _features(rng, acct, wins, close)
        won = rng.random() < _sig(_logit(f, base) + rng.gauss(0, 0.55))
        if won:
            won_dates[acct["name"]].append(close)
        created = close - timedelta(days=int(rng.gauss(95, 35)) if won else int(rng.gauss(80, 40)))
        row = _row(i, acct, f, max(created, close - timedelta(days=400)), close, won)
        if not won:
            row["Reason Lost"] = _reason_lost(rng, f)
        out.append(row)
    return out, base


def _hero_features(base_f):
    """The featured deal reads like the panel in the SDO screenshot: Dopple Ganger, compete team not engaged, quote expired."""
    f = dict(base_f)
    f.update(competitor="Dopple Ganger Inc.", compete_team=False, quote="Expired", decision_maker=False,
             timeline=False, exec=False, demo=True, pushes=1, since=20, acts30=1)
    return f


def generate_to_score(seed=11):
    """The org's open opportunities, with features drawn the same way (account wins come from the org's own closed-won deals)."""
    rng = random.Random(seed + 2)
    won = {r["AccountId"]: int(r["n"]) for r in A.query(
        "SELECT AccountId, COUNT(Id) n FROM Opportunity WHERE IsWon = true AND CloseDate = LAST_N_DAYS:365 GROUP BY AccountId")}
    opps = A.query("SELECT Id, Demo_External_ID__c, Name, AccountId, Account.Name, Account.BillingState, Account.NumberOfEmployees, "
                   "Type, LeadSource, Amount, CreatedDate, CloseDate FROM Opportunity "
                   "WHERE IsClosed = false AND Demo_External_ID__c != null AND Amount > 0 ORDER BY CloseDate")
    from revintel import account360
    hero = account360._featured_account()
    out = []
    for i, o in enumerate(opps, 1):
        a = o["Account"]
        acct = {"name": a["Name"], "state": a.get("BillingState") or "TX", "employees": int(a.get("NumberOfEmployees") or 500)}
        acct["scale"] = max(0.25, min(4.0, acct["employees"] / 400))
        f = _features(rng, acct, won.get(o["AccountId"], 0), date.fromisoformat(o["CloseDate"]))
        f["amount"] = int(o["Amount"])
        f["type"] = o["Type"] or f["type"]
        f["lead"] = o["LeadSource"] or f["lead"]
        if hero and a["Name"] == hero and "Renewal" in o["Name"]:
            f = _hero_features(f)
        created = datetime.fromisoformat(o["CreatedDate"].replace("+0000", "+00:00")).date()
        row = _row(i, acct, f, created, date.fromisoformat(o["CloseDate"]), None, ext=o["Demo_External_ID__c"], oid=o["Id"])
        row["Opportunity Name"] = o["Name"]
        out.append(row)
    return out


# ---- signal check -----------------------------------------------------------------------------------------------

def _design(rows):
    """Numeric design matrix for the check: one-hots (first level dropped) and the numbers."""
    cats = {"Opportunity Type": list(TYPES), "Lead Source": LEADS, "Competitor": ["None"] + COMPETITORS, "Quote Status": QUOTE_STATUS,
            "Contract Terms": ["Standard", "Non-Standard"]}
    bools = ["Compete Team Engaged", "Decision Maker Met", "Executive Meeting", "Interactive Demo", "Timeline Confirmed",
             "Project Budgeted", "ROI Analysis Complete"]
    nums = ["Discount Percent", "Push Count", "Account Wins Past Year", "Activities Last 30 Days", "Days Since Last Activity",
            "Product Count"]
    names, cols = [], []
    for c, levels in cats.items():
        for lv in levels[1:]:
            names.append(f"{c} = {lv}")
            cols.append([1.0 if r[c] == lv else 0.0 for r in rows])
    for b in bools:
        names.append(b)
        cols.append([1.0 if r[b] == "true" else 0.0 for r in rows])
    for n in nums:
        names.append(n)
        cols.append([float(r[n]) for r in rows])
    names.append("Amount (log)")
    cols.append([math.log(max(float(r["Amount"]), 1000)) for r in rows])
    X = np.array(cols, dtype=float).T
    # Dopple Ganger without the compete team engaged: the interaction the story is built on
    inter = np.array([1.0 if r["Competitor"] == COMPETITORS[0] and r["Compete Team Engaged"] != "true" else 0.0 for r in rows])
    return np.column_stack([X, inter]), names + ["Dopple Ganger and compete team NOT engaged"]


def _fit(X, y, iters=25, ridge=1e-3):
    mu, sd = X.mean(0), X.std(0)
    sd[sd == 0] = 1
    Z = np.column_stack([np.ones(len(X)), (X - mu) / sd])
    w = np.zeros(Z.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-Z @ w))
        W = p * (1 - p)
        H = (Z * W[:, None]).T @ Z + ridge * np.eye(Z.shape[1])
        w += np.linalg.solve(H, Z.T @ (y - p))
    return w, Z


def _auc(y, s):
    order = np.argsort(s)
    ranks = np.empty(len(s))
    ranks[order] = np.arange(1, len(s) + 1)
    n1, n0 = y.sum(), len(y) - y.sum()
    return (ranks[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)


def check(rows):
    rows = [r for r in rows if r["Is Won"] in ("true", "false")]
    y = np.array([1.0 if r["Is Won"] == "true" else 0.0 for r in rows])
    X, names = _design(rows)
    cut = int(len(rows) * 0.75)   # fit on the first three quarters in close-date order, test on the most recent
    w, Z = _fit(X[:cut], y[:cut])
    mu, sd = X[:cut].mean(0), X[:cut].std(0)
    sd[sd == 0] = 1
    Zt = np.column_stack([np.ones(len(X) - cut), (X[cut:] - mu) / sd])
    auc = _auc(y[cut:], Zt @ w)
    print(f"  {len(rows)} closed deals, win rate {y.mean():.1%}; held-out AUC {auc:.3f} (an Einstein model should land near this)")
    print("  strongest predictors (standardised logistic coefficients):")
    for i in np.argsort(-np.abs(w[1:]))[:10]:
        print(f"    {w[1:][i]:+.2f}  {names[i]}")
    by = defaultdict(lambda: [0, 0])
    for r in rows:
        k = (r["Competitor"] == COMPETITORS[0], r["Competitor"] != "None", r["Compete Team Engaged"] == "true")
        by[k][0] += r["Is Won"] == "true"
        by[k][1] += 1
    print("  win rate: no competitor "
          f"{sum(v[0] for k, v in by.items() if not k[1]) / max(1, sum(v[1] for k, v in by.items() if not k[1])):.0%}; "
          f"Dopple Ganger, compete team engaged {by[(True, True, True)][0] / max(1, by[(True, True, True)][1]):.0%}, "
          f"not engaged {by[(True, True, False)][0] / max(1, by[(True, True, False)][1]):.0%}")
    return auc


# ---- output -----------------------------------------------------------------------------------------------------

DICTIONARY = [
    # column, Opportunity field (or the field to create), role
    ("Opportunity ID", "Id (to-score file) / synthetic id (training)", "Identifier. Leave out of the model."),
    ("Demo External ID", "Demo_External_ID__c", "Identifier for matching predictions back to records. Leave out."),
    ("Opportunity Name", "Name", "Text. Leave out of the model."),
    ("Account Name", "Account.Name", "Leave out (high cardinality); Account Employees and State carry the useful signal."),
    ("Account State", "Account.BillingState", "Predictor."),
    ("Account Employees", "Account.NumberOfEmployees", "Predictor."),
    ("Opportunity Type", "Type", "Predictor."),
    ("Lead Source", "LeadSource", "Predictor."),
    ("Amount", "Amount", "Predictor."),
    ("Created Date", "CreatedDate", "Leave out (use for ordering, not as a predictor)."),
    ("Close Date", "CloseDate", "Leave out of the model; use it to order train and test by time."),
    ("Product Count", "Count of Products__c", "Predictor (weak)."),
    ("Competitor", "SDO_Sales_Competitor__c", "Predictor. Existing field; its picklist holds Competitor A/B/C today, so add the four names below (or load them as text)."),
    ("Compete Team Engaged", "NEW: Compete_Team_Engaged__c (checkbox)", "Predictor. The panel's 'Engage Deal Compete Team' action."),
    ("Quote Status", "NEW: Quote_Status__c (picklist None/Draft/Presented/Accepted/Expired), or a formula on the synced Quote", "Predictor. The panel's 'Extend Quote' action."),
    ("Decision Maker Met", "NEW: Decision_Maker_Met__c (checkbox), or derived from a logged meeting with the Decision Maker contact role", "Predictor. 'Meet with Decision Maker'."),
    ("Executive Meeting", "Exec_Meeting__c", "Predictor. Existing field."),
    ("Interactive Demo", "Interactive_Demo__c", "Predictor. Existing field."),
    ("Timeline Confirmed", "NEW: Timeline_Confirmed__c (checkbox)", "Predictor. 'Confirm Timeline'."),
    ("Project Budgeted", "SDO_Sales_Project_Budgeted__c", "Predictor. Existing field."),
    ("ROI Analysis Complete", "SDO_Sales_Complete_ROI_Analysis__c", "Predictor. Existing field."),
    ("Contract Terms", "SDO_Sales_Contract_Terms__c", "Predictor. Existing field."),
    ("Discount Percent", "SDO_Sales_Discount__c", "Predictor. Existing field."),
    ("Push Count", "PushCount", "Predictor. Existing field."),
    ("Account Wins Past Year", "NEW: Account_Wins_Past_Year__c (roll-up of closed-won opportunities on the account, last 365 days)", "Predictor. The panel's 'Wins at Account in Past Year'."),
    ("Activities Last 30 Days", "NEW: Activities_Last_30_Days__c (roll-up of tasks and events)", "Predictor."),
    ("Days Since Last Activity", "NEW: formula on LastActivityDate", "Predictor."),
    ("Stage Name", "StageName", "LEAKS the outcome. Leave out of the model."),
    ("Reason Lost", "SDO_Sales_Reason_Lost__c", "LEAKS the outcome (only filled for lost deals). Leave out."),
    ("Is Won", "IsWon", "THE OUTCOME. Analyze: 'Is Won' = true (maximize)."),
]


def write(rows=3500, seed=11):
    os.makedirs(ED_DIR, exist_ok=True)
    train, base = generate_training(rows, seed)
    score = generate_to_score(seed)
    for name, data in (("opportunity_win_training.csv", train), ("opportunity_win_to_score.csv", score)):
        with open(os.path.join(ED_DIR, name), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=COLUMNS)
            w.writeheader()
            w.writerows(data)
    md = ["# Opportunity win-likelihood dataset (Einstein Discovery)\n",
          f"Generated {date.today()} by `python3 -m revintel <demo> ed-dataset`. {len(train)} closed opportunities "
          f"(training) and {len(score)} open opportunities from the demo org (their values, to write onto the records).\n",
          "## How to use\n",
          "1. Upload `opportunity_win_training.csv` as a dataset in CRM Analytics. Skip the columns marked *leave out* (below).",
          "2. New story: outcome **Is Won** (maximize). Use the most recent quarter of close dates as the test set if asked how to split.",
          "3. Deploy the model. It scores the org's own open opportunities from the fields on the Opportunity record, so the NEW "
          "fields below have to exist (`ed-fields` creates them) and hold values on the open deals; `opportunity_win_to_score.csv` "
          "has values consistent with the story for those deals.\n",
          "## The story the data tells\n",
          "- A named competitor lowers the odds; **Dopple Ganger Inc.** hurts most, and most of all when the **deal compete team "
          "is not engaged**. With the team engaged the gap closes.",
          "- An **expired quote** is the largest single drag; an **accepted** one the largest lift.",
          "- A **decision-maker meeting**, a **confirmed timeline**, an **executive meeting**, an **interactive demo**, a budgeted "
          "project and a completed ROI analysis each lift the odds.",
          "- **Wins at the account in the past year** (counted from this data in date order) lift them; **pushed close dates** and "
          "long gaps without activity lower them.",
          f"- Overall win rate in the high 40s. The featured renewal in the to-score file is set up like the SDO panel: Dopple Ganger, compete "
          "team not engaged, expired quote, no decision-maker meeting.\n",
          "## Columns\n", "| Column | Opportunity field | Use |", "|---|---|---|"]
    md += [f"| {c} | {f} | {u} |" for c, f, u in DICTIONARY]
    md += ["", "## Competitors", "", "Dopple Ganger Inc., PoleVision Analytics, GridSight Systems, Keystone Asset Software "
           "(blank = no competitor is recorded as `None`).", "",
           f"Intercept used to calibrate the win rate: {base:.2f}. The effect sizes are in `revintel/ed_dataset.py` (`BASE`, `_logit`)."]
    open(os.path.join(ED_DIR, "data_dictionary.md"), "w").write("\n".join(md) + "\n")
    print(f"Wrote {len(train)} training rows and {len(score)} to-score rows to {ED_DIR}")
    check(train)


# ---- CRM Analytics datasets -------------------------------------------------------------------------------------

DATASETS = {"opportunity_win_training.csv": ("Opportunity_Win_Training", "Opportunity Win Training (Einstein Discovery)")}
RETIRED = ("Opportunity_Win_To_Score",)   # an earlier version also loaded the open deals; a deployed model scores the org's own records
NUMERIC = {"Account Employees", "Amount", "Product Count", "Discount Percent", "Push Count", "Account Wins Past Year",
           "Activities Last 30 Days", "Days Since Last Activity"}
DATES = {"Created Date", "Close Date"}


def _api_name(column):
    return column.replace(" ", "_")


def _metadata(name, label):
    fields = []
    for c in COLUMNS:
        f = {"fullyQualifiedName": _api_name(c), "name": _api_name(c), "label": c, "isSystemField": False}
        if c in NUMERIC:
            f.update({"type": "Numeric", "precision": 18, "scale": 0, "defaultValue": "0"})
        elif c in DATES:
            f.update({"type": "Date", "format": "yyyy-MM-dd"})
        else:
            f["type"] = "Text"
        fields.append(f)
    return {"fileFormat": {"charsetName": "UTF-8", "fieldsDelimitedBy": ",", "linesTerminatedBy": "\n", "numberOfLinesToIgnore": 1},
            "objects": [{"connector": "CSV", "fullyQualifiedName": name, "label": label, "name": name, "fields": fields}]}


def retire():
    """Remove datasets an earlier version of this loader created (only these, by name)."""
    for name in RETIRED:
        found = A.rest(f"/services/data/v62.0/wave/datasets?q={name}")
        for d in (found.get("datasets", []) if isinstance(found, dict) else []):
            if d.get("name") == name:
                A.rest(f"/services/data/v62.0/wave/datasets/{d['id']}", "DELETE", {})
                print(f"  removed the retired dataset {name}")


def upload_csv(name, label, data, metadata, container):
    """One CSV as a CRM Analytics dataset (InsightsExternalData: job, 8 MB parts, process, poll). Overwrites the dataset."""
    import base64
    import time
    job = A.rest("/services/data/v62.0/sobjects/InsightsExternalData", "POST", {
        "EdgemartAlias": name, "EdgemartLabel": label, "EdgemartContainer": container, "Format": "Csv",
        "Operation": "Overwrite", "Action": "None",
        "MetadataJson": base64.b64encode(json.dumps(metadata).encode()).decode()})
    if not isinstance(job, dict) or not job.get("id"):
        raise SystemExit(f"Couldn't start the {name} upload: {json.dumps(job)[:400]}")
    step = 8 * 1024 * 1024
    for i in range(0, len(data), step):
        part = A.rest("/services/data/v62.0/sobjects/InsightsExternalDataPart", "POST", {
            "InsightsExternalDataId": job["id"], "PartNumber": i // step + 1,
            "DataFile": base64.b64encode(data[i:i + step]).decode()})
        if not isinstance(part, dict) or not part.get("id"):
            raise SystemExit(f"Couldn't upload part {i // step + 1} of {name}: {json.dumps(part)[:400]}")
    A.rest(f"/services/data/v62.0/sobjects/InsightsExternalData/{job['id']}", "PATCH", {"Action": "Process"})
    for _ in range(60):
        time.sleep(10)
        st = A.rest(f"/services/data/v62.0/sobjects/InsightsExternalData/{job['id']}")
        status = st.get("Status") if isinstance(st, dict) else None
        if status in ("Completed", "CompletedWithWarnings"):
            print(f"  {name}: {status} ({data.count(10) - 1} rows)")
            return
        if status == "Failed":
            raise SystemExit(f"{name} failed: {st.get('StatusMessage')}")
    raise SystemExit(f"{name} is still processing after 10 minutes: check Data Manager → Monitor.")


def load_to_crma():
    """Upload the training CSV as a CRM Analytics dataset in AIO's own app."""
    from revintel import account360 as P
    app_id = P._app_id()
    app = A.rest(f"/services/data/v62.0/wave/folders/{app_id}")
    container = app.get("name") or P.APP_LABEL.replace(" ", "_")
    for fname, (name, label) in DATASETS.items():
        path = os.path.join(ED_DIR, fname)
        if not os.path.exists(path):
            raise SystemExit(f"{fname} isn't there yet: run ed-dataset first.")
        upload_csv(name, label, open(path, "rb").read(), _metadata(name, label), container)
    retire()
    print(f"The dataset is in the {container} app. In Analytics Studio: Create → Story, pick Opportunity Win Training, "
          "outcome Is_Won (maximize), and leave out the columns the data dictionary marks.")


def run(rows=3500, seed=11, only_check=False, load=False, retire_only=False):
    if retire_only:
        return retire()
    if load:
        return load_to_crma()
    if only_check:
        path = os.path.join(ED_DIR, "opportunity_win_training.csv")
        if not os.path.exists(path):
            raise SystemExit("No training file yet. Run without --check first.")
        check(list(csv.DictReader(open(path, encoding="utf-8"))))
        return
    write(rows, seed)
