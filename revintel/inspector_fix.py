"""Fix the Einstein Account Management Inspector's "Days Since Last Activity" (it reads "–" for every account).

    python3 -m revintel <demo> inspector-fix            # dry run: retrieve the component, show the change, write nothing
    python3 -m revintel <demo> inspector-fix --apply    # back it up, then deploy the patched component

The Inspector is the `Account_Inspector` Analytics component (a WaveComponent, shared by every dashboard that embeds it).
Its `Activity_Details_1` step asks for `["sum", "DaysSinceLastActivity", "DaysSinceLastActivity"]`, but the third entry in the
step's `columns` has no `name` or `header`, so Analytics names that column `C` and the number widget (`number_14`) and the
"Last Activity … days" card (`text_17`) read a field that isn't there. The fix names the column. It also changes the sum to an
average: `Activity2.DaysSinceLastActivity` is one value repeated on each of an account's activities (63 days on all eight of
the featured account's), so a sum over its activities would read 504 days.

The original is saved to out/backups/Account_Inspector.wcomp.orig_<date> first. Idempotent: a patched component is left alone.
Nothing else in the component changes, and no data, recipe or dataset does.
"""

import json
import os
import shutil
import tempfile
from datetime import date

from revintel.config import OUT
from revintel import apply as A

COMPONENT = "Account_Inspector"
FIELD = "DaysSinceLastActivity"


def patch(component):
    """Name the days-since column and average it. Returns True if it changed the component."""
    step = component["steps"]["Activity_Details_1"]
    q = step["query"]
    inner = q["query"] if isinstance(q["query"], dict) else json.loads(q["query"])
    cols = inner["columns"]
    idx = next(i for i, m in enumerate(inner["measures"]) if m[1] == FIELD)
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
    A.sf("project", "retrieve", "start", "-m", f"WaveComponent:{COMPONENT}", "--target-metadata-dir", tmp, "--unzip", "--wait", "10")
    root = os.path.join(tmp, "unpackaged", "unpackaged")
    path = os.path.join(root, "wave", f"{COMPONENT}.wcomp")
    original = open(path, encoding="utf-8").read()
    comp = json.loads(original)
    if not patch(comp):
        print("The Inspector already names its days-since column. Nothing to change.")
        return
    print("Account_Inspector → Activity_Details_1: name the days-since column and average it (it read the sum under a field name "
          "that doesn't exist, so the number showed '–').")
    if not apply:
        print("Dry run: nothing written. Add --apply to back up the component and deploy the fix.")
        return
    os.makedirs(os.path.join(OUT, "backups"), exist_ok=True)
    backup = os.path.join(OUT, "backups", f"{COMPONENT}.wcomp.orig_{date.today()}")
    with open(backup, "w", encoding="utf-8") as fh:
        fh.write(original)
    print(f"Backup: {backup}")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(comp, fh, indent=4, ensure_ascii=False)
    A.sf("project", "deploy", "start", "--metadata-dir", root, "--wait", "10")
    print("Deployed. Reload the Account Management page: the Inspector's Days Since Last Activity now shows a number.")
    shutil.rmtree(tmp, ignore_errors=True)
