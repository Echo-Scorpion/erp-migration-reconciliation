import json
import tempfile
import unittest
from pathlib import Path
from shutil import copytree

ROOT = Path(__file__).resolve().parents[1]
CUTOFF = "2027-01-14T10:00:00Z"


def read(folder, filename="manifest.json"):
    return json.loads((folder / filename).read_bytes())


def write(folder, data, filename="manifest.json"):
    (folder / filename).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def edit(folder, name, old, new):
    p = folder / name
    text = p.read_text(encoding="utf-8")
    assert old in text, old
    p.write_text(text.replace(old, new), encoding="utf-8", newline="")


def corrected(folder):
    edit(folder, "target.csv", "A,C", "A,B")
    edit(folder, "observed.csv", ",C,6", ",B,6")


class BatchCase(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="reconciliation test ")
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.data = self.root / "inputs"
        copytree(ROOT / "samples" / "cutover", self.data)

    def compare(self, **kw):
        from erp_reconcile import compare_exports

        return compare_exports(self.data, **kw)


class ExportTests(BatchCase):
    def test_missing_close_preserves_supported_journal_and_balance_comparison(self):
        (self.data / "observed.csv").unlink()
        r = self.compare()
        self.assertEqual(r, self.compare(engine="sqlite"))
        self.assertEqual((r["outcome"], r["agreement"]), ("incomplete", "different"))
        self.assertEqual(r["parts"], [])
        (check,) = r["available_checks"]
        self.assertEqual(check["first_divergence"], "M2")
        self.assertEqual(check["first"]["source"]["ref"], "source.csv#record=2&lines=2-3")
        self.assertEqual(check["views"], ["expected", "replayed"])
        b, c = check["findings"]
        self.assertEqual((b["expected_ea"], b["replayed_ea"], b["observed_ea"]), (6, 0, None))
        self.assertIsNone(c["origins"]["observed"])
        self.assertEqual(c["origins"]["target"], ["target.csv#record=2&lines=2"])

    def test_unknown_opening_still_allows_first_event_not_balances(self):
        (self.data / "opening.csv").unlink()
        r = self.compare()
        self.assertEqual(r, self.compare(engine="sqlite"))
        self.assertEqual(r["outcome"], "incomplete")
        (check,) = r["available_checks"]
        self.assertEqual(check["first_divergence"], "M2")
        self.assertEqual(check["views"], [])
        self.assertEqual(check["findings"], [])

    def test_missing_reference_keeps_target_to_observed_check(self):
        (self.data / "source.csv").unlink()
        edit(self.data, "observed.csv", ",C,6", ",B,6")
        r = self.compare()
        self.assertEqual(r, self.compare(engine="sqlite"))
        self.assertEqual((r["outcome"], r["agreement"]), ("incomplete", "different"))
        (check,) = r["available_checks"]
        self.assertIsNone(check["first"])
        self.assertEqual(check["views"], ["replayed", "observed"])
        self.assertEqual(check["findings"][1]["replayed_ea"], 6)
        self.assertIsNone(check["findings"][1]["expected_ea"])
        self.assertIsNone(check["findings"][1]["origins"]["source"])

    def test_shared_misconversion_needs_outside_control(self):
        from unittest.mock import patch

        from erp_reconcile.exports import Profile

        corrected(self.data)
        a = read(self.data, "authority.json")
        a["expected_close"] = {
            "0007": [
                {"lot": "L1", "location": "A", "ea": "18"},
                {"lot": "L1", "location": "B", "ea": "6"},
            ]
        }
        write(self.data, a, "authority.json")
        self.assertEqual(self.compare()["outcome"], "match")
        edit(self.data, "observed.csv", ",A,18", ",A,19")
        edit(self.data, "observed.csv", ",B,6", ",B,5")
        # Both readers now share the same deliberately wrong factor.
        with patch.object(Profile, "convert", return_value=5):
            result = self.compare()
            self.assertEqual(result, self.compare(engine="sqlite"))
        self.assertEqual(result["parts"][0]["decision"]["status"], "match")
        self.assertEqual(result["outcome"], "review")
        self.assertEqual(len(result["parts"][0]["control_differences"]), 2)

    def test_trace_complete_export_through_retests(self):
        original = self.compare()
        self.assertEqual(original["outcome"], "review")
        part = original["parts"][0]
        self.assertEqual(part["decision"]["first_divergence"], "M2")
        self.assertEqual(part["first"]["source"]["ref"], "source.csv#record=2&lines=2-3")
        self.assertEqual(part["first"]["target"]["ref"], "target.csv#record=2&lines=2")
        b, c = part["findings"]
        self.assertEqual(b["basis"], "implicit_zero")
        self.assertEqual(b["origins"]["observed"], [])
        self.assertEqual(c["origins"]["observed"], ["observed.csv#record=3&lines=3"])
        self.assertEqual(part["decision"]["expected_total_ea"], 24)
        self.assertEqual(part["decision"]["observed_total_ea"], 24)
        edit(self.data, "target.csv", "A,C", "A,B")
        stale = self.compare()
        self.assertEqual(stale["outcome"], "review")
        self.assertIsNone(stale["parts"][0]["first"])
        edit(self.data, "observed.csv", ",C,6", ",B,6")
        self.assertEqual(self.compare()["outcome"], "match")

    def test_declared_missing_history_and_incomplete_close(self):
        m = read(self.data)
        m["files"]["target"] = None
        write(self.data, m)
        (self.data / "target.csv").unlink()
        result = self.compare()
        self.assertEqual(result["outcome"], "incomplete")
        part = result["parts"][0]
        self.assertEqual(part["agreement"], "different")
        self.assertIsNone(part["decision"]["first_divergence"])
        self.assertIsNone(part["findings"][0]["replayed_ea"])
        m["files"]["observed"]["complete"] = False
        write(self.data, m)
        result = self.compare()
        self.assertEqual(result["parts"], [])
        self.assertEqual(result["outcome"], "incomplete")

    def test_lost_row_duplicate_and_bad_unit(self):
        m = read(self.data)
        m["files"]["source"]["rows"] = 2
        write(self.data, m)
        self.assertEqual(self.compare()["outcome"], "incomplete")
        p = self.data / "source.csv"
        with p.open("a", encoding="utf-8") as f:
            f.write("M2,0007,L1,A,B,6,EA,2027-01-14T09:00:00Z,test\n")
        result = self.compare()
        self.assertEqual(result["outcome"], "invalid")
        self.assertIn("duplicate", str(result["issues"]))
        self.assertIn("record=2", str(result["issues"]))
        self.assertIn("record=3", str(result["issues"]))

    def test_unknown_mapping_and_case(self):
        edit(self.data, "target.csv", "0007", "7")
        result = self.compare()
        self.assertEqual(result["outcome"], "invalid")
        self.assertIn("target.csv#record=2", str(result["issues"]))
        m = read(self.data)
        m["files"]["target"]["maps"] = {"part": {"7": "0007"}}
        write(self.data, m)
        self.assertEqual(self.compare()["outcome"], "review")
        edit(self.data, "target.csv", ",EA", ",ea")
        self.assertIn("unknown_unit", str(self.compare()["issues"]))

    def test_missing_or_conflicting_independent_authority(self):
        corrected(self.data)
        m = read(self.data)
        m["parts"]["0007"]["units"]["BOX"] = 10
        write(self.data, m)
        self.assertEqual(self.compare()["outcome"], "invalid")
        (self.data / "authority.json").unlink()
        result = self.compare()
        self.assertEqual(result["outcome"], "incomplete")
        self.assertEqual(result["parts"][0]["decision"]["status"], "match")

    def test_exact_fractional_quantities_in_ticks(self):
        m = read(self.data)
        m["parts"]["0007"]["scale"] = 2
        write(self.data, m)
        edit(self.data, "source.csv", ",6,EA", ",0.5,BOX")
        edit(self.data, "target.csv", "006", "6.00")
        r = self.compare()["parts"][0]
        self.assertEqual(r["scale"], 2)
        self.assertEqual(r["decision"]["first_divergence"], "M2")
        self.assertEqual(r["decision"]["expected_total_ea"], 2400)
        edit(self.data, "target.csv", "6.00", "6.001")
        self.assertEqual(self.compare()["outcome"], "invalid")
