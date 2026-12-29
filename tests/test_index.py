import sqlite3
import subprocess
import sys

from erp_reconcile import InputError
from tests.test_exports import BatchCase, corrected, edit, read, write


class Pause(Exception):
    pass


class IndexedTests(BatchCase):
    def test_saved_partition_from_a_different_export_is_rejected(self):
        from contextlib import closing
        from shutil import copytree

        from erp_reconcile import compare_exports

        work, other = self.root / "original", self.root / "other"
        clean = self.root / "clean"
        copytree(self.data, clean)
        corrected(clean)
        self.assertEqual(self.compare(engine="sqlite", work=work)["outcome"], "review")
        self.assertEqual(compare_exports(clean, engine="sqlite", work=other)["outcome"], "match")
        # Restore a complete, internally consistent row from a different checkpoint.
        with closing(sqlite3.connect(other / "replay.sqlite3")) as alt:
            saved = alt.execute("SELECT part,body,checksum FROM partitions").fetchall()
        with closing(sqlite3.connect(work / "replay.sqlite3")) as db, db:
            db.executemany("INSERT OR REPLACE INTO partitions VALUES (?,?,?)", saved)
        with self.assertRaisesRegex(InputError, "checkpoint"):
            self.compare(engine="sqlite", work=work)
        self.assertEqual(self.compare()["parts"][0]["decision"]["first_divergence"], "M2")

    def test_exact_intermediate_sums_and_out_of_range_closes(self):
        from tests.test_operations import STAMP, OperationsCase

        limit = 2**63 - 1
        entries = [
            ("A1", "", "A", limit, STAMP),
            ("A2", "", "A", limit, STAMP),
            ("A3", "A", "", limit, STAMP),
            ("A4", "A", "", limit, STAMP),
        ]
        OperationsCase.journals(self, {}, entries, {})
        actual = self.compare(engine="sqlite")
        self.assertEqual(actual, self.compare())
        self.assertEqual(actual["outcome"], "match")
        self.assertEqual(actual["parts"][0]["decision"]["observed_total_ea"], 0)
        OperationsCase.journals(self, {}, entries[:2], {})
        actual = self.compare(engine="sqlite")
        self.assertEqual(actual, self.compare())
        self.assertEqual(actual["outcome"], "invalid")

    def test_changed_input_during_comparison_never_returns_a_decision(self):
        def callback(stage, key):
            if stage == "loaded" and key == "source/1":
                edit(self.data, "source.csv", "A,B,6", "A,B,7")

        with self.assertRaisesRegex(InputError, "changed during"):
            self.compare(engine="sqlite", progress=callback)

    def test_wrong_bin_against_independent_backend(self):
        ref = self.compare()
        self.assertEqual(self.compare(engine="sqlite"), ref)
        corrected(self.data)
        self.assertEqual(self.compare(engine="sqlite"), self.compare())

    def test_interrupted_after_every_durable_effect(self):
        ref = self.compare()
        work = self.root / "checkpoint"
        committed = []

        def stop(stage, key):
            self.assertNotIn((stage, key), committed)
            committed.append((stage, key))
            raise Pause

        for i in range(20):
            try:
                resumed = self.compare(engine="sqlite", work=work, progress=stop, chunk_size=1)
                break
            except Pause:
                continue
        else:
            self.fail("restart made no progress")
        self.assertIn(("partition", "0007"), committed)
        self.assertIn(("chunk", "observed/1"), committed)
        self.assertEqual(ref, resumed)
        self.assertEqual(self.compare(engine="sqlite", work=work), ref)
        corrected(self.data)
        with self.assertRaisesRegex(InputError, "checkpoint"):
            self.compare(engine="sqlite", work=work)

    def test_actual_process_exit_after_ingest(self):
        work = self.root / "new space"
        cmd = """import os,sys
from erp_reconcile import compare_exports
def die(stage,key):
    if stage=="chunk" and key=="source/1":
        os._exit(71)
compare_exports(sys.argv[1],engine="sqlite",work=sys.argv[2],chunk_size=1,progress=die)
"""
        run = subprocess.run(
            [sys.executable, "-B", "-c", cmd, str(self.data), str(work)], capture_output=True
        )
        self.assertEqual(run.returncode, 71, run.stderr)
        self.assertEqual(self.compare(engine="sqlite", work=work), self.compare())

    def test_interruption_releases_staged_export_while_exception_is_live(self):
        from erp_reconcile import capture

        def stop(stage, key):
            if stage == "chunk" and key == "source/1":
                raise Pause

        run = self.root / "run"
        try:
            capture(self.data, run, progress=stop, work=self.root / "cursor", chunk_size=1)
        except Pause:
            self.assertFalse(run.exists())
            self.assertEqual(list(self.root.glob(".freeze-*")), [])
        else:
            self.fail("Did not interrupt")

    def test_unknown_target_signals_and_id_differences(self):
        for before, after in [("M2", "M1"), ("09:00:00", "09:00:01"), ("09:00:01", "10:00:01")]:
            edit(self.data, "target.csv", before, after)
            with self.subTest(change=after):
                self.assertEqual(self.compare(), self.compare(engine="sqlite"))
        m = read(self.data)
        m["files"]["target"] = None
        write(self.data, m)
        (self.data / "target.csv").unlink()
        self.assertEqual(self.compare(), self.compare(engine="sqlite"))

    def test_duplicate_does_not_replay_cached_partition(self):
        work = self.root / "new"
        m = read(self.data)
        m["files"]["source"]["rows"] = 2
        write(self.data, m)
        with (self.data / "source.csv").open("a", encoding="utf-8") as f:
            f.write("M2,0007,L1,A,B,6,EA,2027-01-14T09:00:00Z,again\n")
        for chunk in [1, 5]:
            result = self.compare(engine="sqlite", work=work, chunk_size=chunk)
            self.assertEqual(result["outcome"], "invalid")
            self.assertIn("record=2", str(result["issues"]))
            self.assertIn("record=3", str(result["issues"]))

    def test_work_cannot_pollute_input(self):
        with self.assertRaises(InputError):
            self.compare(engine="sqlite", work=self.data / "state")
        self.assertFalse((self.data / "state").exists())

    def test_reject_corrupt_result(self):
        work = self.root / "corrupt"
        self.compare(engine="sqlite", work=work)
        db = sqlite3.connect(work / "replay.sqlite3")
        with db:
            db.execute("update partitions set body = ?", [b'{"bad":true}'])
        db.close()
        with self.assertRaisesRegex(InputError, "checkpoint"):
            self.compare(engine="sqlite", work=work)

    def test_valid_sqlite_pages_but_changed_rows_or_cursor(self):
        for i, statement in enumerate(
            [
                "UPDATE events SET dst='B' WHERE side='target'",
                "UPDATE stock SET ea=888 WHERE side='opening'",
                "UPDATE progress SET n=0 WHERE role='source'",
                "UPDATE progress SET ignored=1 WHERE role='source'",
                "DELETE FROM events WHERE side='source'",
            ]
        ):
            with self.subTest(sql=statement):
                work = self.root / f"staging-{i}"
                self.compare(engine="sqlite", work=work)
                db = sqlite3.connect(work / "replay.sqlite3")
                with db:
                    db.execute(statement)
                    self.assertEqual(db.execute("PRAGMA quick_check").fetchone(), ("ok",))
                db.close()
                with self.assertRaisesRegex(InputError, "checkpoint"):
                    self.compare(engine="sqlite", work=work)
