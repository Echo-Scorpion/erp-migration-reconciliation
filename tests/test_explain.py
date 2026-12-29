import unittest

from tests.test_contract import fixture, move, packet


class ExplanationTests(unittest.TestCase):
    def test_all_contributing_rows_and_implied_zero(self):
        from erp_reconcile import explain

        packet1 = fixture(1)
        report = explain(packet1)
        self.assertEqual(report["coverage"], "complete")
        self.assertEqual(report["first"]["source"]["ref"], "input.json#/source/1")
        self.assertEqual(report["first"]["target"]["ref"], "input.json#/target/1")
        self.assertEqual(report["first"]["source"]["ea"], 6)
        b, c = report["findings"]
        self.assertEqual(b["origins"]["source"], ["input.json#/source/1"])
        self.assertEqual(b["origins"]["observed"], [])
        self.assertEqual(b["basis"], "implicit_zero")
        self.assertEqual(c["origins"]["observed"], ["input.json#/observed/1"])
        self.assertEqual(c["basis"], "exported")

    def test_snapshot_disagrees_without_event(self):
        from erp_reconcile import explain

        report = explain(fixture(5))
        self.assertEqual(report["coverage"], "snapshot_only")
        self.assertEqual(report["agreement"], "different")
        self.assertIsNone(report["first"])
        self.assertIsNone(report["findings"][0]["origins"]["target"])
        self.assertEqual(explain(packet(target=None))["agreement"], "equal_where_observed")

    def test_invalid_and_reversal(self):
        from erp_reconcile import explain

        report = explain(fixture(6))
        self.assertEqual(report["coverage"], "invalid")
        self.assertEqual(report["error_origin"], "input.json#/target/0")
        rev = explain(fixture(7))
        self.assertEqual(rev["findings"], [])
        self.assertEqual(rev["first"]["source"]["event"], "M2")
        self.assertEqual(rev["agreement"], "different")

    def test_roles_preserve_all_contributors(self):
        from erp_reconcile import explain

        p = packet(source=[move("a", qty=1), move("b", qty=2)], observed=[])
        rows = explain(p)["findings"]
        self.assertEqual(rows[0]["origins"]["source"], ["input.json#/source/0", "input.json#/source/1"])
