"""Business findings use stdout, bad commands or damaged proof use stderr."""

import json
import subprocess
import sys

from tests.test_exports import ROOT, BatchCase


class CommandTests(BatchCase):
    def command(self, *args, expected=0):
        run = subprocess.run(
            [sys.executable, "-B", "-m", "erp_reconcile", *map(str, args)],
            cwd=ROOT,
            capture_output=True,
        )
        self.assertEqual(run.returncode, expected, run.stderr)
        if expected:
            self.assertEqual(run.stdout, b"")
            self.assertIn(b"failed", run.stderr)
            return run.stderr
        self.assertEqual(run.stderr, b"")
        return [json.loads(line) for line in run.stdout.splitlines()]

    def test_operator_journey(self):
        run = self.root / "First run"
        (result,) = self.command("compare", self.data, "--engine", "reference")
        self.assertEqual(result["outcome"], "review")
        (proof,) = self.command("capture", self.data, run, "--work", self.root / "checkpoint")
        self.assertEqual(proof["outcome"], "review")
        self.assertEqual(self.command("verify", run), [proof])
        movements = self.command("trace", run / "inputs", "0007", "L1", "C")
        self.assertEqual(
            [(m["side"], m["signed_ea"]) for m in movements], [("target", 6), ("observed", 6)]
        )
        (note,) = self.command(
            "record",
            run,
            self.root / "notes",
            "--issue",
            "F0001",
            "--owner",
            "inventory",
            "--reviewer",
            "lead",
            "--decision",
            "request_correction",
            "--reason",
            "Review transfer M2",
        )
        self.assertEqual(note["run_id"], proof["run_id"])
        self.assertIsNone(note["retest_id"])
        (run / "report.json").write_bytes(b"{}")
        self.assertIn(b"digest", self.command("verify", run, expected=2))

    def test_bad_command_fails_closed(self):
        self.command("trace", self.data, "0007", "L1", "Missing", expected=2)
        self.command("capture", self.data, self.data / "proof", expected=2)
        self.command(
            "compare", self.data, "--engine", "reference", "--work", self.root / "work", expected=2
        )

    def test_single_adapter_modes(self):
        folder = ROOT / "examples" / "05-no-target-history"
        (legacy,) = self.command("check", folder)
        (extended,) = self.command("explain", folder)
        self.assertEqual(legacy, extended["decision"])
        self.assertEqual(extended["coverage"], "snapshot_only")
