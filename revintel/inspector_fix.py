"""Fix the Einstein Account Management Inspector's "Days Since Last Activity" (it reads "–" for every account).

    python3 -m revintel <demo> inspector-fix            # dry run: retrieve the component, show the change, write nothing
    python3 -m revintel <demo> inspector-fix --apply    # back it up, then deploy the patched component

The Inspector is an Analytics component (a WaveComponent, shared by every dashboard that embeds it). The package ships
copies under different names: `Account_Inspector` (the "Account Inspector Embedded" dashboard) and `Account_Inspector_Leads`
(the Account Health & Upside Signals dashboard's Inspector page, the one the walkthrough opens), and
`Account_Inspector_with_Predictions`. Each copy that has the bug is patched; the others are left alone.
Its `Activity_Details_1` step asks for `["sum", "DaysSinceLastActivity", "DaysSinceLastActivity"]`, but the third entry in the
step's `columns` has no `name` or `header`, so Analytics names that column `C` and the number widget (`number_14`) and the
"Last Activity … days" card (`text_17`) read a field that isn't there. The fix names the column. It also changes the sum to an
average: `Activity2.DaysSinceLastActivity` is one value repeated on each of an account's activities (63 days on all eight of
the featured account's), so a sum over its activities would read 504 days.

The original of each is saved to out/backups/<name>.wcomp.orig_<date> first. Idempotent: a patched component is left alone.
Nothing else in the component changes, and no data, recipe or dataset does.
"""

import json
import os
import shutil
import tempfile
from datetime import date

from revintel.config import OUT
from revintel import apply as A

COMPONENTS = ["Account_Inspector", "Account_Inspector_Leads", "Account_Inspector_with_Predictions"]
FIELD = "DaysSinceLastActivity"


def patch(component):
    """Name the days-since column and average it. Returns True if it changed the component, None if it has no such step."""
    step = (component.get("steps") or {}).get("Activity_Details_1")
    if not step:
        return None
    q = step["query"]
    inner = q["query"] if isinstance(q["query"], dict) else json.loads(q["query"])
    cols = inner.get("columns") or []
    idx = next((i for i, m in enumerate(inner["measures"]) if m[1] == FIELD), None)
    if idx is None or idx >= len(cols):
        return None
    if cols[idx].get("name") == FIELD and inner["measures"][idx][0] == "avg":
        return False
    inner["measures"][idx] = ["avg", FIELD, FIELD]
    cols[idx]["query"]["measures"] = [["avg", FIELD]]
    cols[idx]["name"] = FIELD
    cols[idx]["header"] = FIELD
    if isinstance(q["query"], str):
        q["query"] = json.dumps(inner)
    return True


def run(apply=False):
    tmp = tempfile.mkdtemp(prefix="aio_inspector_")
    A.sf("project", "retrieve", "start", *[x for c in COMPONENTS for x in ("-m", f"WaveComponent:{c}")],
         "--target-metadata-dir", tmp, "--unzip", "--wait", "10")
    root = os.path.join(tmp, "unpackaged", "unpackaged")
    changed = []
    for name in COMPONENTS:
        path = os.path.join(root, "wave", f"{name}.wcomp")
        if not os.path.exists(path):
            print(f"  {name}: not in this org")
            continue
        original = open(path, encoding="utf-8").read()
        comp = json.loads(original)
        result = patch(comp)
        if result is None:
            print(f"  {name}: no days-since step, left alone")
        elif result is False:
            print(f"  {name}: already named")
        else:
            print(f"  {name}: would name the days-since column and average it (it reads '–' otherwise)")
            changed.append((name, path, original, comp))
        if result is not True and os.path.exists(path):
            os.remove(path)   # keep only the components to deploy
            meta = path + "-meta.xml"
            if os.path.exists(meta):
                os.remove(meta)
    if not changed:
        print("Nothing to change.")
        return
    if not apply:
        print("Dry run: nothing written. Add --apply to back up the components and deploy the fix.")
        return
    os.makedirs(os.path.join(OUT, "backups"), exist_ok=True)
    for name, path, original, comp in changed:
        backup = os.path.join(OUT, "backups", f"{name}.wcomp.orig_{date.today()}")
        if not os.path.exists(backup):
            with open(backup, "w", encoding="utf-8") as fh:
                fh.write(original)
        print(f"Backup: {backup}")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(comp, fh, indent=4, ensure_ascii=False)
    pkg = os.path.join(root, "package.xml")   # list only what is deployed, at the API version they were retrieved at
    import re
    version = (re.search(r"<version>([\d.]+)</version>", open(pkg, encoding="utf-8").read()) or [None, "62.0"])[1]
    members = "".join(f"        <members>{n}</members>\n" for n, *_ in changed)
    with open(pkg, "w", encoding="utf-8") as fh:
        fh.write('<?xml version="1.0" encoding="UTF-8"?>\n<Package xmlns="http://soap.sforce.com/2006/04/metadata">\n'
                 f'    <types>\n{members}        <name>WaveComponent</name>\n    </types>\n    <version>{version}</version>\n</Package>\n')
    A.sf("project", "deploy", "start", "--metadata-dir", root, "--wait", "10")
    print("Deployed. Reload the Account Management page: the Inspector's Days Since Last Activity now shows a number.")
    shutil.rmtree(tmp, ignore_errors=True)
