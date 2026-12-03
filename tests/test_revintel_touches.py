"""revintel.touches: the featured deal's overdue task, blank next step and support cases (no org: every call is mocked)."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

_DEMO = tempfile.mkdtemp(prefix="aio_touches_")
with open(os.path.join(_DEMO, "config.json"), "w") as fh:
    fh.write('{"ORG_ALIAS": "test-org"}')
os.environ["REVINTEL_DEMO"] = _DEMO
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from revintel import touches  # noqa: E402

FEATURED = {"account": "Acme Co-op", "account_id": "001A", "lead": "ely", "opp_ext": "X-1", "opp_name": "Acme – Renewal"}
OPP = {"Id": "006A", "Name": "Acme – Renewal", "OwnerId": "005A", "AccountId": "001A", "NextStep": "Send the proposal", "StageName": "Negotiations"}


def fake_query(tasks=(), cases=0, escalated=0, opp=OPP, last=None, service_field=False, events=()):
    def q(soql):
        if "FROM FieldDefinition" in soql:
            return [{"QualifiedApiName": "Demo_Case_ID__c"}] if service_field else []
        if "FROM Opportunity WHERE Demo_External_ID__c" in soql:
            return [dict(opp)]
        if "FROM Event WHERE WhatId" in soql:
            return list(events)
        if "SELECT LastActivityDate FROM Opportunity" in soql:
            return [{"LastActivityDate": last}]
        if "FROM Task WHERE AccountId" in soql or "FROM Event WHERE AccountId" in soql:
            return [{"WhoId": "003A"}, {"WhoId": "003A"}, {"WhoId": "003B"}]
        if "FROM Task WHERE IsClosed = true" in soql:
            return []
        if "FROM Task WHERE IsClosed" in soql:
            return list(tasks)
        if "COUNT(Id) n FROM Case WHERE Account.Demo_External_ID__c != null AND Status" in soql:
            return [{"n": escalated}]
        if "COUNT(Id) n FROM Case" in soql:
            return [{"n": cases}]
        raise AssertionError(soql)
    return q


class TouchesTest(unittest.TestCase):
    def run_touches(self, apply, **kw):
        self.q = mock.MagicMock(side_effect=fake_query(**kw))
        with mock.patch.object(touches, "featured", return_value=FEATURED), \
             mock.patch.object(touches.A, "query", self.q), \
             mock.patch.object(touches.A, "sf") as sf, \
             mock.patch("revintel.cases.run") as cases_run, mock.patch("revintel.cases.sync_escalated") as sync:
            touches.run(apply=apply, quiet=True)
        return sf, cases_run, sync

    def test_dry_run_writes_nothing(self):
        sf, cases_run, sync = self.run_touches(False)
        sf.assert_not_called()
        cases_run.assert_not_called()
        sync.assert_not_called()

    def test_creates_the_task_on_the_accounts_usual_contact_and_clears_the_next_step(self):
        sf, cases_run, _ = self.run_touches(True)
        creates = [c for c in sf.call_args_list if c.args[:3] == ("data", "create", "record")]
        self.assertEqual(len(creates), 2)   # the overdue task and the logged call
        values = next(c.args[-1] for c in creates if "Not Started" in c.args[-1])
        self.assertTrue(any(c.args[2:4] == ("-s", "Event") or "Event" in c.args for c in creates))
        self.assertIn("WhatId=006A", values)
        self.assertIn("WhoId=003A", values)   # the contact the account's other activities name most
        self.assertIn(f"ActivityDate={(date.today() - timedelta(days=19)).isoformat()}", values)
        updates = [c for c in sf.call_args_list if c.args[:3] == ("data", "update", "record")]
        self.assertTrue(any("NextStep=''" in c.args[-1] for c in updates))
        cases_run.assert_called_once_with(apply=True)

    def test_an_existing_task_overdue_enough_is_left_alone(self):
        old = (date.today() - timedelta(days=30)).isoformat()
        sf, _, _ = self.run_touches(True, tasks=[{"Id": "00T1", "ActivityDate": old, "WhoId": "003A"}],
                                    opp={**OPP, "NextStep": None}, cases=5, last="2026-11-01")
        sf.assert_not_called()

    def test_a_task_the_calendar_has_caught_up_with_is_re_dated_and_given_its_contact(self):
        recent = (date.today() - timedelta(days=5)).isoformat()
        sf, _, _ = self.run_touches(True, tasks=[{"Id": "00T1", "ActivityDate": recent, "WhoId": None}],
                                    opp={**OPP, "NextStep": None}, cases=5, last="2026-11-01")
        (call,) = sf.call_args_list
        self.assertEqual(call.args[:3], ("data", "update", "record"))
        self.assertIn("WhoId=003A", call.args[-1])
        self.assertIn("ActivityDate=", call.args[-1])

    def test_a_logged_call_inside_the_overdue_window_is_moved_back(self):
        recent = (date.today() - timedelta(days=5)).isoformat() + "T15:00:00.000+0000"
        sf, _, _ = self.run_touches(True, tasks=[{"Id": "00T1", "ActivityDate": "2020-01-01", "WhoId": "003A"}],
                                    opp={**OPP, "NextStep": None}, cases=5, last="2026-11-01",
                                    events=[{"Id": "00U1", "StartDateTime": recent}])
        (call,) = sf.call_args_list
        self.assertEqual(call.args[:5], ("data", "update", "record", "-s", "Event"))
        self.assertIn(f"StartDateTime={(date.today() - timedelta(days=31)).isoformat()}", call.args[-1])

    def test_escalated_cases_without_the_checkbox_are_synced(self):
        _, _, sync = self.run_touches(True, tasks=[{"Id": "00T1", "ActivityDate": "2020-01-01", "WhoId": "003A"}],
                                      opp={**OPP, "NextStep": None}, cases=9, escalated=3, last="2026-11-01")
        sync.assert_called_once_with(apply=True)

    def test_service_insights_cases_on_the_same_accounts_dont_count_as_ours(self):
        self.run_touches(False, service_field=True)
        counts = [c.args[0] for c in self.q.call_args_list if c.args[0].startswith("SELECT COUNT(Id) n FROM Case WHERE")]
        self.assertIn("AND Demo_Case_ID__c = null", counts[0])

    def test_without_the_service_field_the_case_query_is_unchanged(self):
        self.run_touches(False)
        counts = [c.args[0] for c in self.q.call_args_list if c.args[0].startswith("SELECT COUNT(Id) n FROM Case WHERE")]
        self.assertEqual(counts[0], "SELECT COUNT(Id) n FROM Case WHERE Account.Demo_External_ID__c != null")


if __name__ == "__main__":
    unittest.main()
