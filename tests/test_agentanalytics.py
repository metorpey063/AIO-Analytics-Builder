"""agentanalytics + agentobs: the draft checks, the agent script, the scorers and org Id in the generator, and relink
resolving each link against its own object (no org: every org call is mocked)."""
import copy
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from agentobs import generate as G  # noqa: E402
from agentanalytics import story, deploy  # noqa: E402

CFA = json.load(open(os.path.join(ROOT, "agentanalytics", "assets", "test_story.json")))
FACTS = {"planner_id": "0Pp000000000000", "user_ids": ["005000000000000"], "quality_def": "q",
         "quality_tags": {str(i): f"q{i}" for i in range(1, 6)}}


def spec():
    subs = sorted({a["topic"] for a in CFA["archetypes"]} - {"off_topic"})
    return {"agent": {"label": "Test Agent", "api_name": "Test_Agent", "description": "d", "welcome": "hi",
                      "subagents": [{"name": n, "label": n.title(), "description": "x", "instructions": "y"} for n in subs]},
            "story": {"problem_subagent": CFA["problem"], "summary": "s"},
            "archetypes": copy.deepcopy(CFA["archetypes"]), "trend": dict(CFA["trend"])}


class DraftChecks(unittest.TestCase):
    def test_a_good_story_passes(self):
        self.assertEqual(story.problems(spec()), [])

    def test_bad_api_name(self):
        s = spec(); s["agent"]["api_name"] = "bad__name_"
        self.assertTrue(any("api_name" in p for p in story.problems(s)))

    def test_topic_must_be_a_subagent(self):
        s = spec(); s["archetypes"][0]["topic"] = "nowhere"
        self.assertTrue(any("isn't one of the subagents" in p for p in story.problems(s)))

    def test_fixed_subagents_are_refused(self):
        s = spec(); s["agent"]["subagents"][0]["name"] = "escalation"
        self.assertTrue(any("escalation/off_topic" in p for p in story.problems(s)))

    def test_the_named_problem_must_come_out_worst(self):
        s = spec()
        healthy = next(a["topic"] for a in s["archetypes"] if a["score"][0] >= 4 and a["topic"] != CFA["problem"])
        s["story"]["problem_subagent"] = healthy
        self.assertTrue(any("worst subagent" in p for p in story.problems(s)))

    def test_agent_script_lists_every_subagent_and_the_fixed_ones(self):
        text = story.agent_script(spec(), "agent@example.com")
        self.assertIn('developer_name: "Test_Agent"', text)
        self.assertIn('default_agent_user: "agent@example.com"', text)
        for n in [s["name"] for s in spec()["agent"]["subagents"]] + ["escalation", "off_topic", "ambiguous_question"]:
            self.assertIn(f"@subagent.{n}", text)
            self.assertIn(f"subagent {n}:", text)


class Generator(unittest.TestCase):
    def cfg(self, **kw):
        return {"demo_tag": "T", "agent_api": "Test_Agent", "archetypes": CFA["archetypes"], "trend": CFA["trend"],
                "days": 30, "seed": 3, **kw}

    def test_scorers_add_rows_and_change_nothing_else(self):
        _, plain = G.generate(self.cfg(), FACTS)
        _, scored = G.generate(self.cfg(std_scorers=True), FACTS)
        for k in ("sess", "part", "inter", "msg", "mom", "mi"):
            self.assertEqual(plain[k], scored[k], k)
        names = {r["Developer_Name__c"] for r in scored["td"]}
        self.assertTrue({"std_Deflection_Score", "std_Escalation_Score", "std_Abandonment_Score"} <= names)
        self.assertEqual(len(scored["ta"]) - len(plain["ta"]), 3 * len(plain["sess"]))

    def test_escalated_sessions_end_closed_transferred(self):
        summaries, t = G.generate(self.cfg(std_scorers=True), FACTS)
        ends = [r["Name__c"] for r in t["step"] if r["Ai_Agent_Interaction_Step_Type__c"] == "SESSION_END"]
        self.assertEqual(ends.count("CLOSED_TRANSFERRED"), sum(s["escalated"] for s in summaries))

    def test_org_id_on_every_row_only_when_asked(self):
        _, plain = G.generate(self.cfg(), FACTS)
        _, stamped = G.generate(self.cfg(org_id="00D000000000001AAA"), FACTS)
        self.assertFalse(any("External_Source_Id__c" in r for rows in plain.values() for r in rows))
        self.assertTrue(all(r["External_Source_Id__c"] == "00D000000000001AAA" for rows in stamped.values() for r in rows))


class Relink(unittest.TestCase):
    def test_each_link_resolves_against_its_own_object(self):
        """A moment interaction reuses its interaction's External ID: a message's interaction link must still
        resolve to the interaction, and a link already pointing at the wrong record is repaired."""
        a = deploy.AgentAnalytics.__new__(deploy.AgentAnalytics)
        a.prefix, a.obj, a.cfg = deploy.PREFIX, deploy.objects(deploy.PREFIX), {"org_id": "00DORG"}
        rows = {a.obj["inter"]: [{"Id": "a50INTER", "External_ID__c": "K1"}],
                a.obj["mi"]: [{"Id": "a4sMI", "External_ID__c": "K1"}],
                a.obj["msg"]: [{"Id": "a4qMSG1", "External_ID__c": "M1", "AI_Agent_Interaction__c": "K1", "External_Source_Id__c": None},
                               {"Id": "a4qMSG2", "External_ID__c": "M2", "AI_Agent_Interaction__c": "a4sMI", "External_Source_Id__c": "00DORG"}]}

        def query(soql):
            obj = soql.split(" FROM ")[1].split()[0]
            return [dict(r) for r in rows.get(obj, [])]

        def rest(method, path, body=None):
            obj = path.split("/sobjects/")[1].split("/")[0]
            fields = [{"name": "AI_Agent_Interaction__c"}] if obj == a.obj["msg"] else []
            return 200, {"fields": fields}

        updates = {}
        with mock.patch.object(a, "query", side_effect=query), mock.patch.object(a, "rest", side_effect=rest), \
                mock.patch.object(a, "bulk", side_effect=lambda op, o, r: updates.setdefault(o, []).extend(r)), \
                mock.patch("builtins.print"):
            a.relink()
        msg = {r["Id"]: r for r in updates[a.obj["msg"]]}
        self.assertEqual(msg["a4qMSG1"]["AI_Agent_Interaction__c"], "a50INTER")
        self.assertEqual(msg["a4qMSG1"]["External_Source_Id__c"], "00DORG")
        self.assertEqual(msg["a4qMSG2"]["AI_Agent_Interaction__c"], "a50INTER")   # repaired


class Package(unittest.TestCase):
    def test_every_object_maps_the_org_id_and_the_tag_reference(self):
        dc = json.load(open(os.path.join(deploy.PKG, "datacloud.json")))
        self.assertEqual(len(dc), 11)
        for obj, spec_ in dc.items():
            targets = {f["targetFieldDeveloperName"] for f in spec_["fieldMapping"]}
            self.assertIn("ssot__ExternalSourceId__c", targets, obj)
            self.assertIn("ssot__Id__c", targets, obj)   # Data Cloud requires the DLO's primary key
        self.assertIn("ssot__SourceTagReferenceName__c",
                      {f["targetFieldDeveloperName"] for f in dc["AIO_AIAgentTagDefinition_v2__c"]["fieldMapping"]})

    def test_signature_changes_with_the_package(self):
        before = deploy.package_signature()
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(deploy, "PKG", d):
                self.assertNotEqual(before, deploy.package_signature())


if __name__ == "__main__":
    unittest.main()
