"""dataapps: the app-query -> gateway translation, the app checks, and the Cloud .twbx packaging.

No org or network needed (queries are mocked): python3 -m unittest tests.test_dataapps -v
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dataapps import cloud, common, next as nxt  # noqa: E402

SDM = "VV_Demo_Analytics_834"
PROF = {"sdm": SDM, "label": "VV", "dimensions": [], "measures": [], "calc_measures": [], "calc_dimensions": [],
        "metrics": [], "date": "[Display_Date]"}


class Gateway(unittest.TestCase):
    def test_field_kinds(self):
        key, body, notes = nxt.to_gateway("semantic", {"sourceName": SDM, "fields": [
            {"field": "VV_Demo_Fact.sailing_region", "alias": "region"},
            {"field": "VV_Demo_Fact.firstcontact_resolution", "aggregation": "avg", "alias": "a"},
            {"calculatedFieldApiName": "fcr_clc", "role": "measure", "alias": "fcr"},
            {"calculation": "DATETRUNC('month', [Display_Date])", "alias": "month"},
            {"calculation": "AVG([VV_Demo_Fact].[x]) * 100", "alias": "pct"}],
            "sort": [{"alias": "month", "direction": "asc"}], "limit": 10})
        self.assertEqual(key, "structuredSemanticQuery")
        f = body["fields"]
        self.assertEqual(f[0]["expression"], {"tableField": {"tableName": "VV_Demo_Fact", "name": "sailing_region"}})
        self.assertTrue(f[0]["rowGrouping"])
        self.assertEqual(f[1]["semanticAggregationMethod"], "SEMANTIC_AGGREGATION_METHOD_AVG")
        self.assertEqual(f[2]["semanticAggregationMethod"], "SEMANTIC_AGGREGATION_METHOD_USER_AGG")
        self.assertIn("calculatedDimensionExpression", f[3]["expression"]["calculatedField"])   # no aggregate: dimension
        self.assertIn("calculatedMeasureExpression", f[4]["expression"]["calculatedField"])     # AVG(...): measure
        self.assertEqual(body["options"]["sortOrders"][0]["simpleSortOrder"]["sortingOrder"], "ASC")
        self.assertEqual(body["options"]["limitOptions"], {"limit": 10})

    def test_bad_aggregation_is_an_error(self):
        rows, err, _ = nxt.run_query(None, SDM, "semantic", {"sourceName": SDM, "fields": [
            {"field": "O.f", "aggregation": "average", "alias": "x"}]})
        self.assertIn("not one of", err)

    def test_unverified_filters_are_noted_not_sent(self):
        _, body, notes = nxt.to_gateway("semantic", {"sourceName": SDM, "fields": [{"field": "O.d", "alias": "d"}],
                                                     "filters": [{"field": "O.d", "filterType": "in", "values": ["A"]},
                                                                 {"field": "O.dt", "filterType": "relativeDate",
                                                                  "unit": "month", "amount": 3}]})
        self.assertEqual(body["filter"]["unifiedFilter"]["filters"][0]["operator"], "In")
        self.assertEqual(len(body["filter"]["unifiedFilter"]["filters"]), 1)
        self.assertEqual(len(notes), 1)

    def test_metric_query(self):
        key, body, _ = nxt.to_gateway("metric", {"sourceName": SDM, "metric": "fcr_mtc", "timeGrain": "month"})
        self.assertEqual(key, "structuredMetricQuery")
        self.assertEqual(body["submetricDefinition"], {"metricApiName": "fcr_mtc"})
        self.assertEqual(body["timeGrain"], "Month")


class AppName(unittest.TestCase):
    def test_valid_developer_name(self):
        for slug in ("vv_demo", "acme__retention_", "x" * 80, "3m company"):
            name = nxt.app_name_for(slug)
            self.assertRegex(name, r"^[A-Za-z][A-Za-z0-9_]*$")
            self.assertNotIn("__", name)
            self.assertFalse(name.endswith("_"))
            self.assertLessEqual(len(name), 40)


GOOD_PAGE = """import { PageShell } from '@analytics/data-app-ui-kit/components/react/PageShell';
import { KpiTile } from '@analytics/data-app-ui-kit/components/react/connected/KpiTile';
export default function AIO_vv_demo() {
  return <PageShell><KpiTile queryId="kpi" label="X" trendQueryId="trend" /></PageShell>;
}"""


def spec(*ids, filters=None):
    q = lambda i: {"id": i, "query": {"kind": "semantic", "query": {"sourceName": SDM, "fields": [
        {"calculatedFieldApiName": "x_clc", "role": "measure", "alias": "x"}]}}}
    return {"specVersion": 1, "name": "AIO_vv_demo", "data": {"queries": [q(i) for i in ids], "filters": filters or []}}


class NextChecks(unittest.TestCase):
    def check(self, s, page, rows=([{"x": 1}], None, [])):
        with mock.patch.object(nxt, "run_query", return_value=rows):
            return nxt.check_app(None, PROF, s, page, "AIO_vv_demo")[0]

    def test_good_app_passes(self):
        self.assertEqual(self.check(spec("kpi", "trend"), GOOD_PAGE), [])

    def test_missing_query_id(self):
        self.assertTrue(any('"trend"' in p for p in self.check(spec("kpi"), GOOD_PAGE)))

    def test_unknown_import(self):
        page = "import { Foo } from '@analytics/data-app-ui-kit/components/react/Foo';\n" + GOOD_PAGE
        self.assertTrue(any("Foo" in p for p in self.check(spec("kpi", "trend"), page)))

    def test_wrong_source_and_empty_rows(self):
        s = spec("kpi", "trend")
        s["data"]["queries"][0]["query"]["query"]["sourceName"] = "VV_Demo_Fact"
        problems = self.check(s, GOOD_PAGE, rows=([], None, []))
        self.assertTrue(any("sourceName" in p for p in problems))
        self.assertTrue(any("no rows" in p for p in problems))

    def test_query_boundary_children_must_be_a_function(self):
        bad = ('<QueryBoundary queryId="trend" skeleton={<Skeleton variant="chart" height={420} />}>\n'
               '  <Visual />\n</QueryBoundary>')
        good = bad.replace("<Visual />", "{() => <Visual />}")
        self.assertTrue(any("must be a function" in p for p in nxt._boundary_problems(bad)))
        self.assertEqual(nxt._boundary_problems(good), [])
        self.assertEqual(nxt._boundary_problems('<QueryBoundary queryId="trend" />'), [])

    def test_query_kit_children_and_hooks(self):
        bad = '<Query id="trend" skeleton={<Skeleton variant="chart" />}>\n  <Visual />\n</Query>'
        good = bad.replace("<Visual />", "{(q) => <Visual rows={q.result} />}")
        self.assertTrue(any("must be a function" in p for p in nxt._boundary_problems(bad, "query")))
        self.assertEqual(nxt._boundary_problems(good, "query"), [])
        hook = "const q = useQuery('trend');\n" + good
        self.assertTrue(any("useQuery" in p for p in nxt._boundary_problems(hook, "query")))
        self.assertTrue(any("isn't in this org's kit" in p for p in nxt._boundary_problems(good, "boundary")))

    def test_data_table_needs_entity_and_measures(self):
        # SNHU, 2026-12-17: <DataTable queryId=… /> alone rendered "Cannot read properties of undefined (reading 'map')"
        queries = [{"id": "t", "query": {"kind": "semantic", "query": {"fields": [
            {"field": "F.team", "alias": "team"}, {"calculatedFieldApiName": "r_clc", "alias": "ret"}]}}}]
        self.assertTrue(any("missing entity, measures" in p
                            for p in nxt._required_prop_problems("<DataTable queryId='t' />", queries)))
        good = "<DataTable queryId='t' entity='team' measures={['ret', {field: 'ret', label: 'Now'}]} />"
        self.assertEqual(nxt._required_prop_problems(good, queries), [])
        self.assertTrue(any('"caseload" is not a field alias' in p
                            for p in nxt._required_prop_problems(good.replace("['ret',", "['caseload',"), queries)))

    def test_kit_from_server_findings(self):
        # As printed by the SNHU build (2026-12-17): JSON inside JSON, quotes escaped twice
        old_kit = ('Module \\\\\\"@analytics/data-app-ui-kit/components/react/connected/QueryBoundary\\\\\\" is not in the '
                   'platform vendor or this app\'s packages.')
        self.assertEqual(nxt.kit_from_findings(old_kit, "boundary"), "query")
        self.assertIsNone(nxt.kit_from_findings(old_kit, "query"))
        new_kit = 'Module "@analytics/data-app-ui-kit/components/react/connected/Query" is not in the platform vendor'
        self.assertEqual(nxt.kit_from_findings(new_kit, "query"), "boundary")
        self.assertIsNone(nxt.kit_from_findings("[source-safety/no-data-hook] useQuery reads a query", "query"))

    def test_reference_has_no_kit_placeholders_left(self):
        from dataapps import common as C
        for kit in nxt.KITS.values():
            text = C.read_asset("next_reference.md").replace("{KIT_IMPORTS}", kit["import_lines"]).replace(
                "{KIT_DATA}", kit["data"])
            self.assertNotIn("{KIT_", text)
        self.assertIn("connected/Query'", nxt.KITS["query"]["import_lines"])
        self.assertNotIn("QueryBoundary", nxt.KITS["query"]["import_lines"])

    def test_query_error_is_reported(self):
        problems = self.check(spec("kpi", "trend"), GOOD_PAGE, rows=([], "Missing reference x", []))
        self.assertTrue(any("Missing reference" in p for p in problems))


CLOUD_JS = """AIO.start({title: 'T', filters: ['Region'], render: function (app) {
  app.kpis([{label: 'A', query: 'kpi', field: 'a', trend: {query: 'trend', x: 'm', y: 'a'}}]);
  app.line(app.section('Headline, with commas', 'And text.'), 'trend', {x: 'm', y: 'a'});
}});"""


class CloudChecks(unittest.TestCase):
    prof = {"id": "ds", "fields": [{"fieldCaption": "Region"}, {"fieldCaption": "A"}]}
    queries = {"kpi": {"fields": [{"fieldCaption": "A", "function": "AVG", "fieldAlias": "a"}]},
               "trend": {"fields": [{"fieldCaption": "Date", "function": "TRUNC_MONTH", "fieldAlias": "m"},
                                    {"fieldCaption": "A", "function": "AVG", "fieldAlias": "a"}]}}

    def check(self, queries, js):
        def fake(site, ds, q):
            return [{f["fieldAlias"]: 1 for f in q["fields"]}], None
        with mock.patch.object(cloud, "run_query", side_effect=fake):
            return cloud.check_app(None, self.prof, queries, js)

    def test_good_app_passes(self):
        # Section headlines and text are not mistaken for query ids
        self.assertEqual(self.check(self.queries, CLOUD_JS), [])

    def test_unknown_query_and_filter_field(self):
        js = CLOUD_JS.replace("'trend', {x", "'nope', {x").replace("['Region']", "['Territory']")
        problems = self.check(self.queries, js)
        self.assertTrue(any('"nope"' in p for p in problems))
        self.assertTrue(any("Territory" in p for p in problems))

    def test_forbidden_calls(self):
        problems = self.check(self.queries, CLOUD_JS + "\nfetch('/x');")
        self.assertTrue(any("fetch" in p for p in problems))


    def test_upload_query_id_is_checked(self):
        js = CLOUD_JS.replace("}});", "  app.upload(app.section('Upload targets'), 'nope', {match: ['m']});\n}});")
        self.assertTrue(any('"nope"' in p for p in self.check(self.queries, js)))
        self.assertEqual(self.check(self.queries, js.replace("'nope'", "'trend'")), [])


NODE = shutil.which("node")
AIO_JS = ROOT / "dataapps" / "assets" / "cloud" / "aio.js"
UPLOAD_READ = ROOT / "tests" / "js" / "upload_read.js"
Q_FIELDS = [{"fieldCaption": "Business Unit", "fieldAlias": "bu"}, {"fieldCaption": "Region", "fieldAlias": "region"},
            {"fieldCaption": "Quote Win Rate", "function": "AVG", "fieldAlias": "win"}]
Q_ROWS = [{"bu": "Life Sciences", "region": "EMEA", "win": 0.31}, {"bu": "Life Sciences", "region": "Americas", "win": 0.38},
          {"bu": "Legal Solutions", "region": "EMEA", "win": 0.42}]


@unittest.skipUnless(NODE, "node is not installed")
class CloudUpload(unittest.TestCase):
    """The Cloud runtime's upload reader (CSV + .xlsx with no library) and its join to a query's rows."""

    def run_js(self, path, blend=None):
        args = [NODE, str(UPLOAD_READ), str(AIO_JS), str(path)]
        if blend is not None:
            bpath = Path(path).with_suffix(".blend.json")
            bpath.write_text(json.dumps(blend))
            args.append(str(bpath))
        r = subprocess.run(args, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_csv_values_and_quotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "targets.csv"
            p.write_text('﻿Business Unit,Region,Target Win Rate,Budget,Code,Note\r\n'
                         '"Life Sciences",EMEA,40%,"$1,250,000",007,"Says ""hi"", twice"\r\n'
                         'Legal Solutions,EMEA,0.45,(500),12,\r\n\r\n', encoding="utf-8")
            t = self.run_js(p)["table"]
        self.assertEqual(t["headers"], ["Business Unit", "Region", "Target Win Rate", "Budget", "Code", "Note"])
        r0, r1 = t["rows"]
        self.assertAlmostEqual(r0["Target Win Rate"], 0.40)
        self.assertEqual(r0["Budget"], 1250000)
        self.assertEqual(r0["Code"], "007")          # leading zeros stay text
        self.assertEqual(r0["Note"], 'Says "hi", twice')
        self.assertEqual(r1["Budget"], -500)
        self.assertIsNone(r1["Note"])

    @unittest.skipUnless(importlib.util.find_spec("openpyxl"), "openpyxl is not installed")
    def test_xlsx_strings_numbers_dates_percents(self):
        import datetime
        import openpyxl
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "targets.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Targets"
            ws.append(["Business Unit", "Region", "Target Win Rate", "Month", "Budget"])
            ws.append(["Life Sciences", "EMEA", 0.4, datetime.date(2026, 11, 1), 1250000])
            ws.append(["Legal Solutions", "EMEA & APAC <test>", 0.45, datetime.date(2026, 12, 1), None])
            ws["C2"].number_format = "0%"
            ws["D2"].number_format = "yyyy-mm-dd"
            ws["D3"].number_format = "mmm yy"
            wb.save(p)
            t = self.run_js(p)["table"]
        self.assertEqual(t["headers"], ["Business Unit", "Region", "Target Win Rate", "Month", "Budget"])
        self.assertEqual(t["rows"][0], {"Business Unit": "Life Sciences", "Region": "EMEA", "Target Win Rate": 0.4,
                                        "Month": "2026-11-01", "Budget": 1250000})
        self.assertEqual(t["rows"][1]["Region"], "EMEA & APAC <test>")   # XML entities decoded
        self.assertEqual(t["rows"][1]["Month"], "2026-12-01")
        self.assertIsNone(t["rows"][1]["Budget"])

    def test_old_xls_and_unknown_types_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("old.xls", "notes.pdf"):
                p = Path(tmp) / name
                p.write_bytes(b"x")
                self.assertIn("error", self.run_js(p))

    def test_blend_matches_case_insensitively_and_ranks_the_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "t.csv"
            p.write_text("business unit,REGION,Target Win Rate\nLife Sciences,emea,0.40\nlife sciences,Americas,0.40\n"
                         "Legal Solutions,EMEA,0.40\nLegal Solutions,EMEA,0.50\nSubtitling,APAC,0.30\n")
            b = self.run_js(p, {"qRows": Q_ROWS, "qFields": Q_FIELDS, "o": {
                "match": ["bu", "region"], "compare": [{"field": "win", "against": "Target Win Rate", "goodDirection": "up"}]}})["blend"]
        self.assertEqual(len(b["matched"]), 3)
        self.assertEqual(b["dupes"], 1)
        self.assertEqual(b["unmatched"], ["Subtitling · APAC"])
        gaps = [round(m["deltas"]["win|Target Win Rate"], 2) for m in b["matched"]]
        self.assertEqual(gaps, [-0.09, -0.02, 0.02])     # furthest below target first
        self.assertEqual(b["formats"]["Target Win Rate"], "percent")

    def test_blend_needs_the_match_columns_and_follows_the_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "t.csv"
            p.write_text("Region,Target\nEMEA,0.4\n")
            b = self.run_js(p, {"qRows": Q_ROWS, "qFields": Q_FIELDS, "o": {"match": ["bu", "region"]}})["blend"]
            self.assertIn("Business Unit", b["error"])
            p.write_text("Business Unit,Region,Target\nLife Sciences,EMEA,0.4\nLegal Solutions,EMEA,0.4\n")
            b = self.run_js(p, {"qRows": Q_ROWS[:2], "qFields": Q_FIELDS, "o": {"match": ["bu", "region"]},
                                "filters": {"Business Unit": "Life Sciences"}})["blend"]
        self.assertEqual(len(b["matched"]), 1)
        self.assertEqual(b["narrowed"], 1)
        self.assertEqual(b["unmatched"], [])


class CloudPackage(unittest.TestCase):
    def test_twbx_has_template_runtime_and_wired_datasource(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(common, "ROOT", tmp):
            twbx = cloud.package("acme_demo", "Acme & Co App", "Acme - Demo", "AcmeDemo",
                                 [{"fieldCaption": "Region", "dataType": "STRING"},
                                  {"fieldCaption": "Rate", "dataType": "REAL"},
                                  {"fieldCaption": "Date", "dataType": "DATETIME"}],
                                 {"kpi": {"fields": []}}, "AIO.start({title:'x', render: function(){}});",
                                 "2026.3.4 (20263.26.1118.1554)", "1.0.0")
            names = zipfile.ZipFile(twbx).namelist()
            pkg = "Packages/com.aio.dataapp.acme-demo/"
            for f in ("manifest.json", "extensions/data-app.trex", "content/index.html", "content/src/aio.js",
                      "content/src/aio.css", "content/src/queries.js", "content/src/app.js",
                      "content/src/tableau.extensions.1.latest.min.js"):
                self.assertIn(pkg + f, names)
            twb = zipfile.ZipFile(twbx).read("Acme & Co App.twb").decode()
            self.assertNotIn("TODO", twb)
            self.assertIn("class='sqlproxy'", twb)
            self.assertIn("dbname='AcmeDemo'", twb)
            self.assertIn("Acme &amp; Co App", twb)
            queries_js = zipfile.ZipFile(twbx).read(pkg + "content/src/queries.js").decode()
            self.assertIn('window.AIO_DATASOURCE = "Acme - Demo"', queries_js)


class History(unittest.TestCase):
    def test_push_history_keeps_the_last_versions(self):
        cp = {"app": {"v": 0}, "published": "t0"}
        for i in range(1, 14):
            common.push_history(cp)
            cp["app"] = {"v": i}
        self.assertEqual(len(cp["history"]), 10)
        self.assertEqual(cp["history"][-1]["app"], {"v": 12})
        self.assertEqual(cp["history"][0]["app"], {"v": 3})

    def test_no_app_no_history(self):
        cp = {}
        common.push_history(cp)
        self.assertNotIn("history", cp)


class Embed(unittest.TestCase):
    def test_connected_app_token_shape(self):
        import base64
        from dataapps import embed
        tok = embed._jwt("client-1", "secret-id", "s3cret", "se@example.com")
        head, body, sig = tok.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)
        h = json.loads(base64.urlsafe_b64decode(pad(head)))
        b = json.loads(base64.urlsafe_b64decode(pad(body)))
        self.assertEqual((h["alg"], h["kid"], h["iss"]), ("HS256", "secret-id", "client-1"))
        self.assertEqual((b["aud"], b["sub"], b["scp"]), ("tableau", "se@example.com", ["tableau:views:embed"]))
        self.assertTrue(sig)

    def test_origin_forms(self):
        from dataapps import embed
        self.assertEqual(embed._origin_forms("http://localhost:5100/"), {"http://localhost:5100", "localhost:5100"})


class Checkpoints(unittest.TestCase):
    def test_story_brief_names_the_plan(self):
        cp = {"company": "Virgin Voyages", "story": {"headline": "Satisfaction is slipping"},
              "story_config": {"signal_plan": {"culprit": {"dimension": "Sailing Region", "value": "Mediterranean"},
                                               "counter_trend_metric": "Onboard Spend Index"},
                               "metric_config": [{"label": "FCR", "agg": "Average", "sentiment": "up_is_good",
                                                  "unit": "percent"}]}}
        text = common.story_brief(cp)
        self.assertIn("Sailing Region = Mediterranean", text)
        self.assertIn("Onboard Spend Index", text)
        self.assertIn("FCR (Average, higher is better, percent)", text)
        self.assertEqual(common.metric_hints(cp)["FCR"]["agg"], "average")


if __name__ == "__main__":
    unittest.main()


SCENARIO = {
    "company": "Coeur Mining", "title": "Haul Parking", "headline": "Queue wait is up at South Ridge",
    "entity": {"name": "Haul Truck", "prefix": "HT", "count": 12},
    "events": {"name": "Haul Cycle", "per_day": 20, "days": 365},
    "dimensions": [
        {"name": "Truck Class", "values": ["CAT 777G", "CAT 785D"], "per_entity": True},
        {"name": "Loader", "values": ["Loader L1", "Loader L2"]},
        {"name": "Mineral", "derived_from": "Loader", "map": {"Loader L1": "Silver", "Loader L2": "Gold"}},
        {"name": "Parking Spot", "values": ["P-01", "P-02", "P-03", "P-04"]},
        {"name": "Parking Zone", "derived_from": "Parking Spot",
         "map": {"P-01": "Central Lot", "P-02": "Central Lot", "P-03": "South Ridge Lot", "P-04": "South Ridge Lot"}}],
    "layout": {"Parking Spot": {"P-01": [20, 50], "P-02": [25, 50], "P-03": [80, 90], "P-04": [85, 90]},
               "Loader": {"Loader L1": [20, 10], "Loader L2": [70, 10]}},
    "measures": [
        {"label": "Queue Wait (Min)", "agg": "Average", "sentiment": "up_is_bad", "base_range": [3.5, 6.0],
         "distance": {"from": "Parking Spot", "to": "Loader", "per_unit": 0.03}, "is_primary": True},
        {"label": "Cycle Time (Min)", "agg": "Average", "sentiment": "up_is_bad", "base_range": [25, 32]},
        {"label": "Payload Per Cycle (Tonnes)", "agg": "Average", "sentiment": "up_is_good", "base_range": [95, 110]}],
    "signal": {"measure": "Queue Wait (Min)", "culprit": {"dimension": "Parking Zone", "value": "South Ridge Lot"},
               "culprit_detail": {"dimension": "Mineral", "value": "Silver"}, "magnitude": 0.5,
               "onset_months_ago": 3, "counter_trend_metric": "Payload Per Cycle (Tonnes)"}}


class Scenario(unittest.TestCase):
    def test_good_design_has_no_problems(self):
        from dataapps import scenario
        self.assertEqual(scenario.design_problems(SCENARIO), [])

    def test_design_problems_are_caught(self):
        from dataapps import scenario
        bad = json.loads(json.dumps(SCENARIO))
        bad["dimensions"][2]["map"].pop("Loader L2")                     # map misses a source value
        bad["layout"]["Parking Spot"]["P-01"] = [120, 5]                  # off the grid
        bad["signal"]["culprit"]["value"] = "North Lot"                   # not a value
        bad["signal"]["counter_trend_metric"] = "Queue Wait (Min)"        # same as the primary
        bad["events"]["days"] = 90
        problems = " | ".join(scenario.design_problems(bad))
        for text in ("map is missing", "between 0 and 100", "North Lot", "different measure", "at least 300"):
            self.assertIn(text, problems)

    def test_generated_table_is_in_the_fact_schema(self):
        from dataapps import scenario
        df = scenario.generate(SCENARIO, seed=1)
        for col in ("Record ID", "Date", "Day_Offset", "Entity ID", "Mineral", "Parking Zone",
                    "Queue Wait (Min)", "Parking Spot X", "Loader Y"):
            self.assertIn(col, df.columns)
        self.assertTrue(df["Record ID"].is_unique)
        self.assertTrue((df[df["Loader"] == "Loader L1"]["Mineral"] == "Silver").all())
        self.assertEqual(df.groupby("Entity ID")["Truck Class"].nunique().max(), 1)   # per_entity stays fixed

    def test_configs_mark_positions_as_helpers(self):
        from dataapps import scenario
        metric_config, story_config, story = scenario.configs(SCENARIO)
        self.assertTrue(metric_config[0]["is_primary"])
        helpers = [m["label"] for m in metric_config if m.get("no_metric")]
        self.assertEqual(sorted(helpers), ["Loader X", "Loader Y", "Parking Spot X", "Parking Spot Y"])
        self.assertEqual(story_config["dimension_values"]["Parking Zone"], ["Central Lot", "South Ridge Lot"])
        self.assertEqual(story_config["signal_plan"]["culprit"]["value"], "South Ridge Lot")

    def test_the_problem_lands_in_the_culprit(self):
        from dataapps import scenario
        import pandas as pd
        df = scenario.generate(SCENARIO, seed=3)
        recent = df["Date"] >= pd.Timestamp.today() - pd.Timedelta(days=45)
        early = df["Date"] < pd.Timestamp.today() - pd.Timedelta(days=150)
        def change(zone):
            z = df["Parking Zone"] == zone
            return df[z & recent]["Queue Wait (Min)"].mean() / df[z & early]["Queue Wait (Min)"].mean() - 1
        self.assertGreater(change("South Ridge Lot"), 0.2)
        self.assertLess(abs(change("Central Lot")), 0.1)


class ScenarioReuse(unittest.TestCase):
    """Step 3's text and the attached files reach the data model design, and changing them redesigns it."""
    def test_ask_and_files_count(self):
        from dataapps import scenario
        root = tempfile.mkdtemp()
        with mock.patch.object(common, "ROOT", root), \
             mock.patch.object(scenario, "build_data", return_value=([], "", True)), \
             mock.patch.object(scenario, "summary_text", return_value=""):
            calls = []
            def fake_design(c, d, s, a=""):
                common.app_dir(s)
                calls.append(a)
                return {**SCENARIO, "company": c, "description": d, "ask": a, "context_sig": scenario.context_sig(s)}
            with mock.patch.object(scenario, "design", side_effect=fake_design):
                go = lambda ask: scenario.describe("next", "p", "Mizzou", "retention", slug="mz", plan_only=True, ask=ask)
                go("goal 95%")
                go("goal 95%")                       # nothing changed: reused
                go("goal 95%, now 92.3%")            # new step 3 text: redesigned
                common.save_context("mz", [{"name": "plan.pdf", "type": "text", "text": "Strategic plan"}])
                go("goal 95%, now 92.3%")            # new file: redesigned
            self.assertEqual(calls, ["goal 95%", "goal 95%, now 92.3%", "goal 95%, now 92.3%"])

    def test_ask_reaches_design_prompt(self):
        from dataapps import scenario
        root = tempfile.mkdtemp()
        with mock.patch.object(common, "ROOT", root), \
             mock.patch.object(common, "ask_claude", return_value=dict(SCENARIO)) as ask:
            scenario.design("Mizzou", "retention", "mz", ask="current 92.3%, goal 95%")
        self.assertIn("current 92.3%, goal 95%", ask.call_args.args[1])


class ScenarioChange(unittest.TestCase):
    """SNHU, 2026-12-18: the chat said it couldn't add fields to a Describe-it demo, whose data AIO generated."""
    NEW = {"label": "Term-to-Term Retention Rate", "agg": "Average", "sentiment": "up_is_good", "base_range": [0.6, 0.8]}

    def test_change_redesigns_the_saved_model_and_reloads(self):
        from dataapps import scenario
        root = tempfile.mkdtemp()
        with mock.patch.object(common, "ROOT", root):
            common.app_dir("mz")
            json.dump({**SCENARIO, "description": "haul parking", "ask": ""}, open(scenario.plan_path("mz"), "w"))
            revised = {**SCENARIO, "measures": SCENARIO["measures"] + [self.NEW],
                       "dimensions": SCENARIO["dimensions"] + [{"name": "Support Model", "values": ["GPS", "Concierge"]}]}
            with mock.patch.object(common, "ask_claude", return_value=revised) as ask, \
                 mock.patch.object(scenario, "build_data", return_value=([], "", True)) as data, \
                 mock.patch.object(scenario, "summary_text", return_value=""):
                scenario.describe("next", "p", "", "", slug="mz", plan_only=True, change="add term-to-term retention")
            prompt = ask.call_args.args[1]
            saved = json.load(open(scenario.plan_path("mz")))
        self.assertIn("add term-to-term retention", prompt)
        self.assertIn('"Queue Wait (Min)"', prompt)           # the current model goes with the request
        self.assertEqual(saved["description"], "haul parking")  # what the model was designed from is kept
        self.assertIn("Term-to-Term Retention Rate", [m["label"] for m in saved["measures"]])
        self.assertTrue(data.called)
        self.assertEqual(scenario.new_fields(SCENARIO, revised), ["Term-to-Term Retention Rate", "Support Model"])

    def test_change_needs_a_describe_it_model(self):
        from dataapps import scenario
        with mock.patch.object(common, "ROOT", tempfile.mkdtemp()):
            with self.assertRaises(SystemExit):
                scenario.describe("next", "p", "", "", slug="nope", plan_only=True, change="add a field")


class ChatDataIntent(unittest.TestCase):
    """A request for new fields goes to describe --change, only on a demo whose data AIO generated."""
    def chat(self, generated, intent):
        sys.path.insert(0, str(ROOT / "web-ui"))
        import app as webapp
        from dataapps import scenario
        root = tempfile.mkdtemp()
        with mock.patch.object(common, "ROOT", root):
            common.save_cp("sn", "next", {"app": {"page": "x", "spec": {}}, "profile": "p", "sdm": "S", "workspace": "W"})
            if generated:
                json.dump(SCENARIO, open(scenario.plan_path("sn"), "w"))
            with mock.patch.object(common, "quick_claude", return_value=json.dumps({"intent": intent, "answer": "ok"})) as q, \
                 mock.patch.object(webapp, "_da_start", return_value="da_1") as start:
                r = webapp.app.test_client().post("/api/data-apps/next/chat", json={"slug": "sn", "message": "add support model"},
                                                  headers={"Host": "localhost:5100", "Origin": "http://localhost:5100"})
        return r.get_json(), q.call_args.args[0], start.call_args

    def test_generated_data_routes_to_describe(self):
        r, system, start = self.chat(True, "data")
        cmd = start.args[3]
        self.assertEqual(r["action"], "describe")
        self.assertIn('"data"', system)
        self.assertEqual(cmd[cmd.index("describe") + 1:cmd.index("describe") + 5], ["--profile", "p", "--slug", "sn"])
        self.assertIn("--change", cmd)

    def test_model_data_has_no_data_intent(self):
        r, system, start = self.chat(False, "data")
        self.assertNotIn('"data"', system)
        self.assertEqual(r["action"], "build")   # an unknown intent falls back to a page change


class DataAppTools(unittest.TestCase):
    """Without Data Apps (Beta) the org's MCP server has no create_data_app: stop before any work."""
    def check(self, listed=None, error=None):
        client = mock.Mock()
        client.list_tools.side_effect = RuntimeError(error) if error else None
        client.list_tools.return_value = listed
        org = mock.Mock(label="Brad's org")
        with mock.patch.object(nxt, "mcp_for", return_value=client):
            nxt.require_data_app_tools(org)

    def test_missing_tool_stops(self):
        with self.assertRaises(SystemExit) as e:
            self.check({"tools": [{"name": "create_visualization"}]})
        self.assertIn("Data Apps (Beta)", str(e.exception))

    def test_tool_present_passes(self):
        self.check({"tools": [{"name": "create_data_app"}, {"name": "publish_data_app"}]})

    def test_unlisted_or_paged_carries_on(self):
        self.check(error="MCP tool call failed: 500")
        self.check({"tools": [{"name": "create_visualization"}], "nextCursor": "p2"})


class DesignQuestions(unittest.TestCase):
    """Claude's questions about the look, and the answers reaching the build's --ask."""
    def test_questions_parsed_and_trimmed(self):
        reply = '```json\n{"questions": [{"id": "colors", "question": "Which colors?", "options": ["Mizzou gold #F1B82D", "Neutral"]},' \
                '{"id": "x", "question": "No options?", "options": []}, {"question": "Theme?", "options": ["Light", "Dark"]}]}\n```'
        with mock.patch("revintel.llm.call", return_value=reply) as call:
            qs = common.design_questions("Mizzou", "retention, goal 95%",
                                         [{"name": "plan.pdf", "type": "text", "text": "Strategic plan text"}])
        self.assertEqual([q["question"] for q in qs], ["Which colors?", "Theme?"])
        self.assertIn("Strategic plan text", call.call_args.args[1])

    def test_design_brief(self):
        self.assertEqual(common.design_brief([]), "")
        text = common.design_brief([{"question": "Which colors?", "answer": "Gold and black"}, {"question": "Theme?", "answer": ""}])
        self.assertIn("- Which colors: Gold and black", text)
        self.assertNotIn("Theme", text)


class NoTemplates(unittest.TestCase):
    def test_sitemap_not_shipped_or_importable(self):
        src = Path(nxt.__file__).read_text()
        self.assertNotIn("next_sitemap.tsx", src)
        self.assertFalse((Path(nxt.__file__).parent / "assets" / "next_sitemap.tsx").exists())
        ref = (Path(nxt.__file__).parent / "assets" / "next_reference.md").read_text()
        for word in ("SiteMap", "haul", "truck", "loader"):
            self.assertNotIn(word, ref)


class CutOffRetry(unittest.TestCase):
    def test_cut_off_reply_is_asked_again_with_more_room(self):
        from revintel import llm
        sizes = []

        def fake(system, user, raw_path=None, effort="high", max_tokens=64000):
            sizes.append((max_tokens, effort))
            if max_tokens < common.CUTOFF_RETRY_TOKENS:
                raise llm.CutOff(max_tokens)
            return {"page": "ok"}

        with mock.patch.object(llm, "ask_json", side_effect=fake):
            self.assertEqual(common.ask_claude("s", "u", None), {"page": "ok"})
        self.assertEqual(sizes, [(48000, "high"), (common.CUTOFF_RETRY_TOKENS, common.CUTOFF_RETRY_EFFORT)])

    def test_cut_off_twice_stops_with_the_message(self):
        from revintel import llm
        with mock.patch.object(llm, "ask_json", side_effect=lambda *a, **k: (_ for _ in ()).throw(llm.CutOff(k["max_tokens"]))):
            with self.assertRaises(SystemExit) as e:
                common.ask_claude("s", "u", None)
        self.assertIn("128,000", str(e.exception))


class RevisionKeepsSpec(unittest.TestCase):
    def author(self, reply, current):
        captured = {}

        def check(org, prof, spec, page, app_name, brand=False, kit=None):
            captured["spec"] = spec
            return [], []

        with mock.patch.object(nxt, "probes", return_value=""), \
                mock.patch.object(common, "ask_claude", return_value=reply), \
                mock.patch.object(nxt, "check_app", side_effect=check), \
                mock.patch.object(common, "with_context", side_effect=lambda slug, prompt: prompt):
            out = nxt.author(None, PROF, "vv_demo", "AIO_vv_demo", "VV", "", "", current, "make it 3D" if current else None)
        return out, captured["spec"]

    def test_unchanged_spec_keeps_the_current_one(self):
        current = {"spec": spec("kpi", "trend"), "page": GOOD_PAGE}
        out, used = self.author({"spec": "unchanged", "page": GOOD_PAGE, "changes": "3D"}, current)
        self.assertEqual(used, current["spec"])
        self.assertEqual(out["spec"], current["spec"])

    def test_a_new_spec_is_used(self):
        current = {"spec": spec("kpi"), "page": GOOD_PAGE}
        new = spec("kpi", "trend")
        out, used = self.author({"spec": new, "page": GOOD_PAGE}, current)
        self.assertEqual(used, new)

    def test_prompt_offers_unchanged_only_on_a_revision(self):
        current = {"spec": spec("kpi"), "page": "x" * 70000}
        p = nxt.author_prompt(PROF, "", "", "", "AIO_vv_demo", "VV", current, "restyle")
        self.assertIn('"spec": "unchanged"', p)
        self.assertIn("x" * 70000, p)   # the whole current page, not cut at 60,000 characters
        self.assertNotIn('"spec": "unchanged"', nxt.author_prompt(PROF, "", "", "", "AIO_vv_demo", "VV"))
