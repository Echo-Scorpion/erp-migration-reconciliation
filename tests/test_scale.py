import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from erp_reconcile import capture, verify_bundle


class ScaleControls(unittest.TestCase):
    def test_closed_form_and_both_implementations(self):
        from qa.workload import generate, validate

        for count in [128, 258, 1000]:
            with self.subTest(count=count), TemporaryDirectory() as temp:
                root = Path(temp)
                generate(root / "stock", count, 8, 4)
                run = root / "bundle"
                proof = capture(root / "stock", run, engine="sqlite", chunk_size=13)
                self.assertEqual(verify_bundle(run), proof)
                report = json.loads((run / "report.json").read_bytes())
                self.assertEqual(validate(report, count, 8, 4), 2)
                report["parts"][0]["closing"]["expected"][0]["ea"] += 1
                with self.assertRaises(AssertionError):
                    validate(report, count, 8, 4)
