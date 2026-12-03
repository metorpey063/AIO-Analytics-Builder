"""revintel.agent + agent_model: answer checks, column types, model payloads (no org)."""
import json
import os
import sys
import tempfile
import unittest

_DEMO = tempfile.mkdtemp(prefix="aio_agent_")
with open(os.path.join(_DEMO, "config.json"), "w") as fh:
    json.dump({"ORG_ALIAS": "test-org", "CUSTOMER_LABEL": "Acme", "CHURN_PRODUCT": "SW",
               "PRODUCTS": {"SW": {"name": "Acme Software", "label": "Software", "family": "Software"}}}, fh)
os.environ["REVINTEL_DEMO"] = _DEMO
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from revintel import agent, agent_model as M  # noqa: E402


class CheckTest(unittest.TestCase):
    def test_expected_name_and_alternatives(self):
        self.assertEqual(agent._check("Ely East leads with $448K", ["Ely East"]), [])
        self.assertEqual(agent._check("The US Mid-Market team leads", [("Ely East", "US Mid-Market")]), [])
        self.assertEqual(agent._check("Vince West", ["Ely East"]), ["Ely East"])

    def test_refusals_are_misses(self):
        self.assertTrue(agent._check("I can't show both at once", []))
        self.assertTrue(agent._check("Pipeline is $6M. Closed won data is not included.", []))
        self.assertTrue(agent._check("I could not answer because I failed to generate a semantic query.", []))


class SchemaTest(unittest.TestCase):
    def test_types(self):
        rows = [{"Record_Id": 1, "Close_Date": "2026-01-01", "Amount": 10.5, "Owner": "A", "Days": "", "_owner_id": "x"},
                {"Record_Id": 2, "Close_Date": "", "Amount": 3, "Owner": "B", "Days": 4, "_owner_id": "y"}]
        cols = dict(M.schema({"deals": rows})["deals"])
        self.assertEqual(cols, {"Record_Id": "Text", "Close_Date": "Date", "Amount": "Number", "Owner": "Text", "Days": "Number"})

    def test_data_objects_split_dims_and_measures(self):
        cp = {"streams": {"deals": {"dlo": "X__dll"}}}
        do = M.data_objects({"deals": [("Record_Id", "Text"), ("Amount", "Number"), ("Engagement_Score", "Number"),
                                       ("Close_Date", "Date")]}, cp)[0]
        self.assertEqual(do["apiName"], "Deals")
        self.assertEqual({m["apiName"]: m["aggregationType"] for m in do["semanticMeasurements"]},
                         {"Amount": "Sum", "Engagement_Score": "Average"})
        self.assertEqual([d["dataObjectFieldName"] for d in do["semanticDimensions"]], ["Record_Id__c", "Close_Date__c"])

    def test_calcs_reference_their_tables(self):
        for api, _, expr, _, _ in M.CALCS:
            self.assertNotIn("[D].", expr, api)
            self.assertTrue(api.endswith("_clc"))
        calcs = {c[0] for c in M.CALCS}
        self.assertTrue(all(m[0] in calcs for m in M.METRICS))

    def test_business_preferences_format(self):
        prefs = M.business_preferences({"leader": "Elliot", "counter": "Cindy", "culprit": "Ely"})
        self.assertTrue(all(l.startswith("# ") for l in prefs.splitlines()))
        self.assertIn("Elliot", prefs)
        self.assertLess(len(prefs), 30000)


if __name__ == "__main__":
    unittest.main()
