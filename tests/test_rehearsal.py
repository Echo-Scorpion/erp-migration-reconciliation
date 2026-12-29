import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


class RehearsalTest(unittest.TestCase):
    def test_restarted_reader_requires_prior_durable_receipt(self):
        import sqlite3
        from contextlib import closing

        from qa.receipt_reader import display
        from tests.test_exports import ROOT

        with TemporaryDirectory() as folder:
            export = ROOT / "samples" / "workflow" / "target.csv"
            db = Path(folder) / "qa.sqlite3"
            with self.assertRaisesRegex(ValueError, "persisted"):
                display(export, db, restart=True)
            self.assertFalse(db.exists())
            self.assertEqual(display(export, db), 6)
            self.assertEqual(display(export, db, restart=True), 6)
            with closing(sqlite3.connect(db)) as setup, setup:
                setup.execute("DELETE FROM receipt")
            with self.assertRaisesRegex(ValueError, "persisted"):
                display(export, db, restart=True)
            with closing(sqlite3.connect(db)) as check:
                self.assertEqual(check.execute("SELECT count(*) FROM receipt").fetchone(), (0,))

    def test_entire_offline_exercise(self):
        from qa.rehearsal import rehearse

        with TemporaryDirectory(prefix="isolated rehearsal ") as temp:
            output = Path(temp) / "Review"
            result = rehearse(output)
            self.assertEqual(
                result["decisions"],
                ["review", "review", "match", "match", "match", "match", "incomplete"],
            )
            self.assertTrue(result["restart_equal"])
            self.assertEqual(result["readback"], [6, 6])
            self.assertEqual(
                result["decisions"], json.loads((output / "summary.json").read_bytes())["decisions"]
            )
            self.assertTrue((output / "index.html").is_file())
            self.assertEqual(len(list(output.glob("*/proof.json"))), 7)
            self.assertEqual(len(list((output / "notes").glob("*.json"))), 2)
            with self.assertRaises(FileExistsError):
                rehearse(output)
