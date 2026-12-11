import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import crma_transfer as ct

FIX = os.path.join(ROOT, "tests", "fixtures", "crma_transfer")
DASH = json.load(open(os.path.join(FIX, "vv_dashboard.json")))
XMD = json.load(open(os.path.join(FIX, "vv_xmd_main.json")))
SRC_DS, SRC_VER = "0Fbfj000001bKK9CAM", "0Fcfj00000Aef1uCAB"


class FakeResp:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.ok, self.text = data, status, status < 400, json.dumps(data)

    def json(self):
        return self._d


class Refs(unittest.TestCase):
    def test_flex_and_sources_found(self):
        self.assertEqual(ct.refs(DASH["state"])["datasets"], ["vv"])

    def test_saql_load_by_name_and_by_id(self):
        st = {"steps": {"a": {"type": "saql", "query": 'q = load &quot;Case1&quot;;'},
                        "b": {"type": "saql", "query": f'q = load "{SRC_DS}/{SRC_VER}";'}},
              "filters": [{"dataset": {"name": "User3"}}]}
        self.assertEqual(ct.refs(st)["datasets"], sorted(["Case1", "User3", SRC_DS]))

    def test_component_image_link(self):
        st = {"widgets": {
            "c": {"type": "component", "parameters": {"source": {"type": "lightningComponent", "name": "c__x"}}},
            "i": {"type": "image", "parameters": {}},
            "l": {"type": "link", "parameters": {"destinationType": "dashboard", "destinationLink": {"name": "Other"}}}}}
        r = ct.refs(st)
        self.assertEqual((r["components"], r["images"], r["links"][0]["target"]), (["c__x"], 1, "Other"))


class Fields(unittest.TestCase):
    def test_derived_date_parts_skipped(self):
        names = [f[0] for f in ct.dataset_fields(XMD)]
        self.assertIn("date", names)
        self.assertNotIn("date_Year", names)
        self.assertNotIn("date_sec_epoch", names)
        self.assertIn("net_cabin_yield", names)
        self.assertEqual(dict((f[0], f[2]) for f in ct.dataset_fields(XMD))["date"], "Date")


class Rewrite(unittest.TestCase):
    ds_map = {"vv": {"id": "0Fbg7000000TARGET", "name": "vv_copy"}, SRC_DS: {"id": "0Fbg7000000TARGET", "name": "vv_copy"}}

    def test_renamed_dataset_everywhere(self):
        st = ct.rewrite_state(DASH["state"], self.ds_map, {SRC_DS: "0Fbg7000000TARGET"})
        text = json.dumps(st)
        self.assertNotIn(SRC_DS, text)
        for s in st["steps"].values():
            self.assertEqual(s["datasets"], [{"id": "0Fbg7000000TARGET", "name": "vv_copy"}])
            for so in (s["query"].get("sources", []) if isinstance(s["query"], dict) else []):
                self.assertEqual(so["name"], "vv_copy")
            if isinstance(s["query"], dict) and "query" in s["query"]:
                self.assertNotIn("&quot;", s["query"]["query"])

    def test_saql_load_becomes_target_name(self):
        st = {"steps": {"a": {"type": "saql", "datasets": [{"id": SRC_DS, "name": "vv", "label": "x", "url": "u"}],
                              "query": f'q = load &quot;{SRC_DS}/{SRC_VER}&quot;;\nq = load &quot;vv&quot;;'}}}
        out = ct.rewrite_state(st, self.ds_map, {SRC_DS: "0Fbg7000000TARGET", SRC_VER: "0Fcg7000000TVER"})
        self.assertEqual(out["steps"]["a"]["query"], 'q = load "vv_copy";\nq = load "vv_copy";')

    def test_table_cleanup(self):
        st = {"widgets": {"t": {"type": "table", "parameters": {"headerProperties": {}, "evenRowColor": None, "oddRowColor": "#fff"}}}}
        p = ct.rewrite_state(st, {}, {})["widgets"]["t"]["parameters"]
        self.assertEqual(p, {"oddRowColor": "#fff"})

    def test_leftover_scan_catches_planted_id(self):
        st = ct.rewrite_state(DASH["state"], self.ds_map, {SRC_DS: "0Fbg7000000TARGET"})
        st["steps"]["trend_goal"]["note"] = "0Fbfj0000019P54CAE"
        self.assertEqual(ct.leftover_ids(st, {"0Fbg7000000TARGET"}), ["0Fbfj0000019P54CAE"])

    def test_clean_state_has_no_leftovers(self):
        st = ct.rewrite_state(DASH["state"], self.ds_map, {SRC_DS: "0Fbg7000000TARGET"})
        self.assertEqual(ct.leftover_ids(st, {"0Fbg7000000TARGET"}), [])


class Collision(unittest.TestCase):
    def pick(self, existing, cp):
        def fake(org, name):
            return existing.get(name)
        with mock.patch.object(ct, "find_dataset", fake):
            return ct.pick_dataset_name(None, "vv", cp)

    def test_absent(self):
        self.assertEqual(self.pick({}, {}), ("vv", "create + copy rows"))

    def test_ours_is_updated(self):
        self.assertEqual(self.pick({"vv": {"id": "0Fb1"}}, {"created": {"datasets": ["0Fb1"]}})[1],
                         "update rows (this transfer)")

    def test_not_ours_gets_copy_name(self):
        self.assertEqual(self.pick({"vv": {"id": "0Fb9"}}, {})[0], "vv_copy")

    def test_copy_taken_goes_to_copy2(self):
        self.assertEqual(self.pick({"vv": {"id": "a"}, "vv_copy": {"id": "b"}}, {})[0], "vv_copy2")


class Analyze(unittest.TestCase):
    def pkg(self, **kw):
        d = {"label": "D", "name": "D", "managed": False, "template": "", "refs": {"components": [], "images": 0, "links": [], "datasets": []}}
        ds = {"name": "x", "type": "default", "connector": "CSV", "multi_value": [], "predicate": "", "rows": 5, "xmd_user": {}}
        d.update(kw.get("d", {})); ds.update(kw.get("ds", {}))
        return {"dashboards": {"1": d}, "datasets": {"x": ds}}

    def test_managed_blocked(self):
        self.assertTrue(ct.analyze(self.pkg(d={"managed": True, "template": "sfdc_internal__X"}))["blocked"])

    def test_live_dataset_blocked(self):
        self.assertTrue(ct.analyze(self.pkg(ds={"type": "trended", "connector": "SfdcReport"}))["blocked"])

    def test_recipe_dataset_warns_predicate_noted(self):
        a = ct.analyze(self.pkg(ds={"connector": "datapool", "predicate": "'o' == \"$User.Id\""}))
        self.assertEqual(len(a["warnings"]), 2)
        self.assertFalse(a["blocked"])

    def test_row_cap(self):
        self.assertTrue(ct.analyze(self.pkg(ds={"rows": 10}), max_rows=5)["blocked"])


class XmdCopy(unittest.TestCase):
    def test_strips_readonly_and_unknown_fields(self):
        sent = {}

        def fake(org, method, path, **kw):
            if method == "GET":
                return FakeResp({"dimensions": [{"field": "a"}], "measures": []})
            sent.update(kw["json"])
            return FakeResp({})
        user = {"createdBy": 1, "type": "user", "language": "en", "url": "u", "dataset": {},
                "dimensions": [{"field": "a", "label": "A"}, {"field": "gone"}], "measures": []}
        with mock.patch.object(ct, "wave", fake):
            self.assertTrue(ct.copy_user_xmd(None, "d", "v", user))
        self.assertEqual(sent["dimensions"], [{"field": "a", "label": "A"}])
        self.assertFalse(set(sent) & set(ct.XMD_READONLY))


if __name__ == "__main__":
    unittest.main()
