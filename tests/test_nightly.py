"""A complete later export can reuse only a proven, unchanged prefix."""

from unittest.mock import patch

from erp_reconcile import InputError, capture, compare_exports, verify_bundle
from erp_reconcile.validation import canonical
from tests.test_exports import BatchCase, corrected, edit, read, write


class NightlyTests(BatchCase):
    def setUp(self):
        super().setUp()
        corrected(self.data)
        self.prior = self.root / "prior"
        self.run = self.root / "night"
        m = read(self.data)
        m["parts"]["OTHER"] = m["parts"]["0007"]
        write(self.data, m)
        a = read(self.data, "authority.json")
        a["units"]["OTHER"] = a["units"]["0007"]
        write(self.data, a, "authority.json")
        capture(self.data, self.prior, engine="reference")
        m["cutoff"] = "2027-01-15T10:00:00Z"
        write(self.data, m)

    def append(self, event, time, src, dst, qty):
        m = read(self.data)
        for role, line in [
            ("source", f"{event},0007,L1,{src},{dst},{qty},EA,{time},late export"),
            ("target", f"0007,{event},{time},L1,{src},{dst},{qty},EA"),
        ]:
            m["files"][role]["rows"] += 1
            with (self.data / (role + ".csv")).open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
        write(self.data, m)

    def check_run(self, engine="sqlite", **kw):
        proof = capture(self.data, self.run, kind="nightly", previous=self.prior, engine=engine, **kw)
        expected = compare_exports(self.data)
        self.assertEqual(canonical(expected), (self.run / "report.json").read_bytes())
        self.assertEqual(verify_bundle(self.run, previous=self.prior), proof)
        self.assertEqual(verify_bundle(self.run), proof)
        self.assertEqual(capture(self.data, self.run, previous=self.prior, kind="nightly"), proof)
        plan = read(self.run, "changes.json")["replay"]
        return proof, {row["part"]: row for row in plan}

    def test_new_movement_from_verified_close(self):
        self.append("M3", "2027-01-15T10:00:00Z", "B", "A", 1)
        edit(self.data, "observed.csv", ",A,18", ",A,19")
        edit(self.data, "observed.csv", ",B,6", ",B,5")
        proof, plan = self.check_run()
        self.assertEqual(proof["outcome"], "match")
        self.assertEqual(plan["0007"]["method"], "incremental")
        self.assertEqual(plan["0007"]["new_rows"], {"source": 1, "target": 1})
        self.assertEqual(plan["OTHER"]["method"], "incremental")

    def test_incremental_replay_actually_skips_the_prefix(self):
        from erp_reconcile.inventory import apply

        seen = []

        def watch(state, movement):
            seen.append(movement.event)
            apply(state, movement)

        self.append("M3", "2027-01-15T09:00:00Z", "A", "C", 2)
        with patch("erp_reconcile.inventory.apply", side_effect=watch):
            capture(self.data, self.run, kind="nightly", previous=self.prior, engine="reference")
        self.assertEqual(seen, ["M3", "M3"])
        self.assertEqual(verify_bundle(self.run, engine="sqlite")["outcome"], "review")
        self.assertIsNone(read(self.run, "report.json")["parts"][0]["first"])

    def test_late_reversal_invalidates_only_affected_part(self):
        self.append("M2-R", "2027-01-14T09:15:00Z", "B", "A", 6)
        (self.data / "observed.csv").write_text(
            "part,lot,location,ea\n0007,L1,A,24\n", encoding="utf-8"
        )
        m = read(self.data)
        m["files"]["observed"]["rows"] = 1
        write(self.data, m)
        proof, plan = self.check_run()
        self.assertEqual(proof["outcome"], "match")
        self.assertEqual(plan["0007"]["method"], "full")
        self.assertEqual(plan["0007"]["reasons"], ["source_prefix_changed", "target_prefix_changed"])
        self.assertEqual(plan["OTHER"]["method"], "incremental")

    def test_only_target_history_rewritten(self):
        edit(self.data, "target.csv", "A,B", "A,C")
        proof, plan = self.check_run("reference")
        self.assertEqual(proof["outcome"], "review")
        self.assertEqual(
            read(self.run, "report.json")["parts"][0]["decision"]["first_divergence"], "M2"
        )
        self.assertEqual(plan["0007"]["reasons"], ["target_prefix_changed"])

    def test_changed_policy_and_interrupted_night(self):
        m = read(self.data)
        m["mapping_revision"] = "terms-2"
        write(self.data, m)
        work = self.root / "checkpoint"

        def interrupt(stage, key):
            if stage == "partition":
                raise InterruptedError

        with self.assertRaises(InterruptedError):
            capture(
                self.data, self.run, previous=self.prior, kind="nightly", work=work, progress=interrupt
            )
        self.assertFalse(self.run.exists())
        _, plan = self.check_run(work=work)
        self.assertEqual(plan["0007"]["reasons"], ["policy_changed"])

    def test_missing_history_never_carries_forward(self):
        (self.data / "target.csv").unlink()
        proof, plan = self.check_run()
        self.assertEqual(proof["outcome"], "incomplete")
        self.assertEqual(plan["0007"]["method"], "full")
        self.assertIsNone(read(self.run, "report.json")["parts"][0]["closing"]["replayed"])

    def test_dropped_part_cannot_make_a_clean_successor(self):
        m = read(self.data)
        del m["parts"]["OTHER"]
        write(self.data, m)
        a = read(self.data, "authority.json")
        del a["units"]["OTHER"]
        write(self.data, a, "authority.json")
        with self.assertRaisesRegex(InputError, "scope"):
            capture(self.data, self.run, kind="nightly", previous=self.prior)

    def test_backwards_cutoff_is_rejected(self):
        m = read(self.data)
        m["cutoff"] = "2027-01-14T10:00:00Z"
        write(self.data, m)
        with self.assertRaisesRegex(InputError, "advance"):
            capture(self.data, self.run, kind="nightly", previous=self.prior)
