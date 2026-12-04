"""One demo config for every revintel test file (not a test itself: no test_ prefix).

revintel.config reads REVINTEL_DEMO once, at its first import, so test files that each wrote their own config
and set the variable broke each other in a shared run: the first file to import revintel won, and the others
ran against its config (test_revintel_agent saw no PRODUCTS after test_revintel_touches). Import this module
before anything from revintel; Python caches it, so the config is written and the variable set once per
process. Put every key a revintel test needs here.
"""
import json
import os
import sys
import tempfile

CONFIG = {
    "ORG_ALIAS": "test-org",
    "CUSTOMER_LABEL": "Acme",
    "CHURN_PRODUCT": "SW",
    "PRODUCTS": {"SW": {"name": "Acme Software", "label": "Software", "family": "Software"}},
    "SEGMENTS": {},
}

DEMO = tempfile.mkdtemp(prefix="aio_revintel_test_")
with open(os.path.join(DEMO, "config.json"), "w") as fh:
    json.dump(CONFIG, fh)
os.environ["REVINTEL_DEMO"] = DEMO
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
