"""The morning digest for a Rev Intel demo: each rep's deals, proposals, contracts, projects and quiet accounts,
emailed to the presenter at 6:30 every morning (the presenter's time zone in Salesforce).

    python3 -m revintel <demo> digest              # dry run: who gets a digest, when, and who receives it
    python3 -m revintel <demo> digest --apply      # deploy the Apex class (with its test) and schedule it daily
    python3 -m revintel <demo> digest --send       # send today's digest now (rehearsal, or live in the demo)
    python3 -m revintel <demo> digest --preview    # write each rep's email to out/digest_<rep>.html (nothing sent)
    python3 -m revintel <demo> digest --remove     # unschedule it (the class stays in the org)

The Apex (revintel/assets/digest/) reads the demo's own records (Demo_External_ID__c starting with EXT_PREFIX) and
applies the Account Lifecycle dashboard's alert rules, so run `lifecycle --apply` first. A run that fails emails
the error to the recipient's user record and retries 20 minutes later, twice at most; the dry run shows pending
retries. An email that seems missing has usually been filed by a mail filter: Gmail filters for Salesforce mail
(sender email@<org id>...) label it and skip the inbox. The org's SingleEmail count isn't proof either way: it
stayed at 0 after a send the debug log showed queued (EMAIL_QUEUE). Emails go to the recipient's
user record (setTargetObjectId), which doesn't count against the org's daily email limit.
Tune it with DIGEST = {"reps": "featured" | "all" | ["Name", ...], "recipient": "<username>", "time": "06:30",
"to": ["you@company.com"]}. Without "to" the emails go to the recipient's user email, which in demo orgs is often a
plus address (name+orgid@...); "to" sends to a real address instead, against the org's daily single-email limit.
"""

import json
import os
import shutil
import tempfile

from revintel import apply as A
from revintel.config import C, OUT

CLASSES = ["AIO_Lifecycle_Digest", "AIO_Lifecycle_Digest_Test"]
SRC = os.path.join(os.path.dirname(__file__), "assets", "digest")
API = "62.0"


def _settings():
    s = {"reps": "featured", "time": "06:30", **(getattr(C, "DIGEST", None) or {})}
    s["job"] = f"AIO Digest {C.EXT_PREFIX}"
    return s


def _recipient(s):
    username = s.get("recipient") or A.sf("org", "display").get("username")
    u = A.query(f"SELECT Id, Name, Email, TimeZoneSidKey FROM User WHERE Username = '{username}'")
    if not u:
        raise SystemExit(f"No user with username {username} in {C.ORG_ALIAS}.")
    return u[0]


def _reps(s):
    """[(Id, Name)] of the reps whose digests are sent."""
    opps = A.query("SELECT OwnerId, Owner.Name, Demo_External_ID__c FROM Opportunity WHERE IsClosed = false AND "
                   f"Demo_External_ID__c LIKE '{C.EXT_PREFIX}-%'")
    owners = {o["OwnerId"]: o["Owner"]["Name"] for o in opps}
    want = s["reps"]
    if want == "all":
        return sorted(owners.items(), key=lambda x: x[1])
    if want == "featured":
        f = os.path.join(OUT, "featured.json")
        ext = json.load(open(f)).get("opp_ext") if os.path.exists(f) else None
        hit = [o for o in opps if o["Demo_External_ID__c"] == ext]
        if not hit:
            raise SystemExit("No featured deal (out/featured.json): run `walkthrough` first, or set DIGEST reps.")
        return [(hit[0]["OwnerId"], hit[0]["Owner"]["Name"])]
    names = set(want)
    picked = [(i, n) for i, n in owners.items() if n in names]
    missing = names - {n for _, n in picked}
    if missing:
        raise SystemExit(f"These DIGEST reps own no open demo deals: {', '.join(sorted(missing))}")
    return picked


def _constructor(s, recipient, reps):
    dash = A.load_cp().get("lifecycle_dashboard") or ""
    ids = ", ".join(f"'{i}'" for i, _ in reps)
    to = ", ".join(f"'{a}'" for a in _to(s))
    return (f"new AIO_Lifecycle_Digest('{C.EXT_PREFIX}', '{recipient['Id']}', new List<Id>{{ {ids} }}, "
            f"{repr(dash) if dash else 'null'}, {'new List<String>{ ' + to + ' }' if to else 'null'})").replace('"', "'")


def _to(s):
    """DIGEST "to": addresses that get the emails instead of the recipient's user email (a string or a list)."""
    to = s.get("to") or []
    to = [to] if isinstance(to, str) else list(to)
    for a in to:
        if "@" not in a or "'" in a:
            raise SystemExit(f"DIGEST to: {a!r} isn't an email address.")
    return to


def _anon(code):
    f = tempfile.NamedTemporaryFile("w", suffix=".apex", delete=False)
    f.write(code)
    f.close()
    r = A.sf("apex", "run", "--file", f.name, check=False)
    os.unlink(f.name)
    if not r.get("success"):
        raise SystemExit(f"Apex failed: {r.get('compileProblem') or r.get('exceptionMessage') or r}")
    return r.get("logs", "")


def _debug(logs, marker):
    """The value a System.debug('<marker>' + x) printed (the log also echoes the source line, so read USER_DEBUG only)."""
    for ln in logs.splitlines():
        if "USER_DEBUG" in ln and marker in ln:
            return ln.split(marker, 1)[1].strip()
    return None


def _unschedule(job):
    """Aborts the daily job and any retries it scheduled ('<job> retry N HHmm')."""
    return (f"for (CronTrigger t : [SELECT Id FROM CronTrigger WHERE CronJobDetail.Name = '{job}' "
            f"OR CronJobDetail.Name LIKE '{job} retry %']) {{ System.abortJob(t.Id); }}\n")


def _scheduled(job):
    r = A.query(f"SELECT Id, State, NextFireTime, PreviousFireTime FROM CronTrigger WHERE CronJobDetail.Name = '{job}'")
    return r[0] if r else None


def _status(job):
    """What the last run did: the org keeps no record of a scheduled run, so read what it leaves behind (pending
    retries = a run failed; it also emailed the error to the recipient) and today's single-email count."""
    retries = A.query(f"SELECT CronJobDetail.Name, NextFireTime FROM CronTrigger WHERE CronJobDetail.Name LIKE '{job} retry %' "
                      "AND State = 'WAITING'")
    for r in retries:
        print(f"  a run failed: {r['CronJobDetail']['Name']} tries again at {r['NextFireTime']} (the error was emailed)")
    lim = (A.rest("/services/data/v62.0/limits") or {}).get("SingleEmail") or {}
    if lim:
        print(f"  single emails sent today (org-wide, resets daily): {lim['Max'] - lim['Remaining']} of {lim['Max']}")


def _deploy():
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "classes"))
    for c in CLASSES:
        shutil.copy(os.path.join(SRC, c + ".cls"), os.path.join(d, "classes", c + ".cls"))
        with open(os.path.join(d, "classes", c + ".cls-meta.xml"), "w") as fh:
            fh.write('<?xml version="1.0" encoding="UTF-8"?>\n<ApexClass xmlns="http://soap.sforce.com/2006/04/metadata">\n'
                     f'    <apiVersion>{API}</apiVersion>\n    <status>Active</status>\n</ApexClass>\n')
    members = "".join(f"        <members>{c}</members>\n" for c in CLASSES)
    with open(os.path.join(d, "package.xml"), "w") as fh:
        fh.write('<?xml version="1.0" encoding="UTF-8"?>\n<Package xmlns="http://soap.sforce.com/2006/04/metadata">\n'
                 f'    <types>\n{members}        <name>ApexClass</name>\n    </types>\n    <version>{API}</version>\n</Package>\n')
    r = A.sf("project", "deploy", "start", "--metadata-dir", d, "--wait", "15", "--test-level", "RunSpecifiedTests",
             "--tests", CLASSES[1], check=False)
    shutil.rmtree(d, ignore_errors=True)
    if r.get("status") not in ("Succeeded", None) or not r.get("success", r.get("status") == "Succeeded"):
        det = r.get("details", {}) if isinstance(r, dict) else {}
        problems = [f"{x.get('fullName')}: {x.get('problem')}" for x in det.get("componentFailures", []) or [] if isinstance(x, dict)]
        tests = det.get("runTestResult", {}).get("failures", []) or []
        tests = tests if isinstance(tests, list) else [tests]
        problems += [f"{t.get('methodName')}: {t.get('message')}" for t in tests]
        raise SystemExit("Deploy failed:\n  " + "\n  ".join(problems or [json.dumps(r)[:1500]]))


def preview(s, recipient, reps):
    """Writes each rep's digest HTML to out/digest_<rep>.html (nothing is sent)."""
    paths = []
    for rid, name in reps:
        code = (f"AIO_Lifecycle_Digest d = {_constructor(s, recipient, [(rid, name)])};\n"
                f"Map<Id, AIO_Lifecycle_Digest.Digest> m = d.collect(Date.today());\n"
                f"User u = [SELECT Id, Name, FirstName FROM User WHERE Id = '{rid}'];\n"
                "if (!m.isEmpty()) {\n"
                "  System.debug('AIO_SUBJECT=' + d.subject(u, m.values()[0]));\n"
                "  System.debug('AIO_HTML=' + d.html(u, m.values()[0], Date.today()));\n}")
        logs = _anon(code)
        subject, html = _debug(logs, "AIO_SUBJECT=") or "", _debug(logs, "AIO_HTML=") or ""
        path = os.path.join(OUT, f"digest_{name.split()[0].lower()}.html")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"<!-- Subject: {subject} -->\n<html><head><meta charset='utf-8'></head><body style='margin:24px'>{html}</body></html>\n")
        print(f"  {name}: {subject or 'nothing to send today'}  -> {path}")
        paths.append(path)
    return paths


def run(apply=False, send=False, remove=False, show=False):
    s = _settings()
    if remove:
        _anon(_unschedule(s["job"]))
        print(f"Unscheduled {s['job']}. The Apex class stays in the org.")
        return
    recipient = _recipient(s)
    reps = _reps(s)
    hh, mm = (int(x) for x in s["time"].split(":"))
    job = _scheduled(s["job"])
    dest = ", ".join(_to(s)) or recipient["Email"]
    print(f"Digest for {', '.join(n for _, n in reps)} -> {dest}")
    print(f"  daily at {s['time']} {recipient['TimeZoneSidKey']}; job '{s['job']}': "
          f"{'scheduled, last ran ' + str(job.get('PreviousFireTime')) + ', next ' + job['NextFireTime'] if job else 'not scheduled'}")
    _status(s["job"])
    if apply:
        if job:   # a class with a pending job can't be redeployed
            _anon(_unschedule(s["job"]))
        print("  deploying the Apex class and running its test...")
        _deploy()
        _anon(_unschedule(s["job"]) + f"System.schedule('{s['job']}', '0 {mm} {hh} * * ?', {_constructor(s, recipient, reps)});")
        job = _scheduled(s["job"])
        print(f"  scheduled: next run {job['NextFireTime'] if job else '?'}")
    if send:
        logs = _anon(f"System.debug('AIO_SENT=' + {_constructor(s, recipient, reps)}.send());")
        sent = _debug(logs, "AIO_SENT=") or "?"
        print(f"  sent {sent} digest email(s) to {dest}")
    if show:
        preview(s, recipient, reps)
    if not (apply or send or show):
        print("Dry run: nothing written. --apply deploys and schedules it; --send sends today's digest now.")
