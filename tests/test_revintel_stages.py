"""revintel: the renewal stage ladder (with and without a proposal stage) and business units from products (no org)."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import revintel_demo  # noqa: E402,F401  (one shared demo config for every revintel test; see the module)

from revintel import business_unit, config  # noqa: E402

BASE = {"early": "Created", "mid": "Discovery", "late": "Negotiation", "confirmed": "Commit"}


class RenewalStageTest(unittest.TestCase):
    def stage(self, days, confirm=0.9, **extra):
        with mock.patch.dict(config.RENEWAL_STAGES, {**BASE, **extra}, clear=True):
            return config.renewal_stage(days, confirm)

    def test_without_a_proposal_stage_the_ladder_is_unchanged(self):
        self.assertEqual(self.stage(90), "Created")
        self.assertEqual(self.stage(70), "Discovery")
        self.assertEqual(self.stage(50), "Negotiation")
        self.assertEqual(self.stage(30), "Negotiation")
        self.assertEqual(self.stage(10, confirm=0.1), "Commit")
        self.assertEqual(self.stage(10, confirm=0.9), "Negotiation")

    def test_a_proposal_stage_sits_between_mid_and_late(self):
        self.assertEqual(self.stage(70, proposal="Proposal Sent"), "Discovery")
        self.assertEqual(self.stage(50, proposal="Proposal Sent"), "Proposal Sent")
        self.assertEqual(self.stage(39, proposal="Proposal Sent"), "Negotiation")
        self.assertEqual(self.stage(10, confirm=0.1, proposal="Proposal Sent"), "Commit")


class BusinessUnitTest(unittest.TestCase):
    def test_a_deal_takes_its_largest_products_unit(self):
        products = {"WOOD": {"name": "Wood Program", "label": "Wood"}, "STEEL": {"name": "Steel Program", "label": "Steel"}}
        lines = [{"OpportunityId": "006A", "TotalPrice": 100, "Product2": {"Name": "Wood Program"}},
                 {"OpportunityId": "006A", "TotalPrice": 900, "Product2": {"Name": "Steel Program"}},
                 {"OpportunityId": "006B", "TotalPrice": 50, "Product2": {"Name": "Wood Program"}},
                 {"OpportunityId": "006C", "TotalPrice": 50, "Product2": {"Name": "Unmapped"}}]
        settings = {"units": ["Wood", "Steel"], "products": {"WOOD": "Wood", "STEEL": "Steel"}}
        with mock.patch.object(business_unit, "opt", return_value=settings), \
                mock.patch.object(business_unit.C, "PRODUCTS", products, create=True), \
                mock.patch.object(business_unit.C, "EXT_PREFIX", "AIO-T", create=True), \
                mock.patch.object(business_unit.A, "query", return_value=lines):
            units, want = business_unit.plan()
        self.assertEqual(units, ["Wood", "Steel"])
        self.assertEqual(want, {"006A": "Steel", "006B": "Wood"})

    def test_an_unknown_product_key_is_refused(self):
        with mock.patch.object(business_unit, "opt", return_value={"units": ["Wood"], "products": {"NOPE": "Wood"}}):
            with self.assertRaises(SystemExit):
                business_unit.plan()


if __name__ == "__main__":
    unittest.main()
