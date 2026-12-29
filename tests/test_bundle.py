import csv
import hashlib
from shutil import copytree

from erp_reconcile import InputError
from tests.test_exports import BatchCase, corrected, edit, read, write


def inventory(directory):
    return {
        p.relative_to(directory): hashlib.sha256(p.read_bytes()).digest()
        for p in directory.rglob("*")
        if p.is_file()
    }


class BundleTests(BatchCase):
    def test_interrupted_callback_is_never_published_as_input_error(self):
        from erp_reconcile import capture, verify_bundle

        base = self.root / "frozen"
        scratch = self.root / "scratch"

        def stop(stage, key):
            if stage == "partition":
                raise ValueError("external interruption")

        with self.assertRaisesRegex(ValueError, "external interruption"):
            capture(self.data, base, work=scratch, progress=stop)
        self.assertFalse(base.exists())
        proof = capture(self.data, base, work=scratch)
        self.assertEqual(proof["outcome"], "review")
        self.assertEqual(proof, verify_bundle(base))

    def test_same_cutoff_cannot_change_an_independent_answer_to_achieve_match(self):
        from erp_reconcile import capture

        corrected(self.data)
        rules = read(self.data, "authority.json")
        rows = [{"lot": "L1", "location": "A", "ea": "17"}, {"lot": "L1", "location": "B", "ea": "6"}]
        rules["expected_close"] = {"0007": rows}
        write(self.data, rules, "authority.json")
        base = self.root / "frozen"
        self.assertEqual(capture(self.data, base)["outcome"], "review")
        rows[0]["ea"] = "18"
        write(self.data, rules, "authority.json")
        with self.assertRaisesRegex(InputError, "control"):
            capture(self.data, self.root / "silenced", previous=base)
        self.assertFalse((self.root / "silenced").exists())

    def test_partial_evidence_preserves_outside_control(self):
        from erp_reconcile import capture, verify_bundle

        corrected(self.data)
        rules = read(self.data, "authority.json")
        rules["expected_close"] = {
            "0007": [
                {"lot": "L1", "location": "A", "ea": "17"},
                {"lot": "L1", "location": "B", "ea": "6"},
            ]
        }
        write(self.data, rules, "authority.json")
        manifest = read(self.data)
        manifest["files"]["observed"]["complete"] = False
        write(self.data, manifest)
        report = self.compare()
        self.assertEqual(report, self.compare(engine="sqlite"))
        self.assertEqual((report["outcome"], report["agreement"]), ("incomplete", "different"))
        (check,) = report["available_checks"]
        (diff,) = check["control_differences"]
        self.assertEqual((diff["authority_ea"], diff["expected_ea"]), (17, 18))
        self.assertIsNone(diff["origins"]["observed"])
        self.assertIsNone(check["first"])
        base = self.root / "base"
        self.assertEqual(capture(self.data, base), verify_bundle(base))
        self.assertIn(
            "authority.json#/expected_close/0007/0", (base / "review.html").read_text(encoding="utf-8")
        )

    def test_limited_history_views_still_survive_replay(self):
        from erp_reconcile import capture, verify_bundle

        (self.data / "observed.csv").unlink()
        folder = self.root / "partial"
        proof = capture(self.data, folder)
        self.assertEqual(proof["outcome"], "incomplete")
        self.assertEqual(proof, verify_bundle(folder))
        html = (folder / "review.html").read_text(encoding="utf-8")
        self.assertIn("First unequal movement · M2", html)
        self.assertIn("Unknown", html)
        self.assertNotIn("Absent from complete close", html)

    def test_independent_copy_review_retest_and_replay(self):
        from erp_reconcile import capture, record_review, verify_bundle

        r1, r2, r3 = [self.root / n for n in ("run one", "R2", "R3")]
        raw = inventory(self.data)
        original = capture(self.data, r1, engine="reference")
        self.assertEqual(raw, inventory(self.data))
        self.assertEqual(original["outcome"], "review")
        self.assertEqual(verify_bundle(r1, engine="sqlite")["run_id"], original["run_id"])
        saved = inventory(r1)
        self.assertEqual(capture(self.data, r1), original)
        self.assertEqual(saved, inventory(r1))
        with (r1 / "worksheet.csv").open(encoding="utf-8", newline="") as f:
            records = list(csv.DictReader(f))
        self.assertEqual(len(records), 3)
        for r in records:
            for name in ["owner_role", "reviewer_role", "reason", "decision", "retest_id"]:
                self.assertEqual(r[name], "")
        edit(self.data, "target.csv", "A,C", "A,B")
        with self.assertRaises(InputError):
            capture(self.data, r1)
        second = capture(self.data, r2, previous=r1)
        self.assertEqual(second["outcome"], "review")
        self.assertIsNone(read(r2, "report.json")["parts"][0]["first"])
        changes = read(r2, "changes.json")["findings"]
        self.assertEqual(
            [(x["prior"], x["current"], x["comparison"]) for x in changes],
            [
                ("F0001", None, "not_reported"),
                ("F0002", "F0001", "changed"),
                ("F0003", "F0002", "changed"),
            ],
        )
        edit(self.data, "observed.csv", ",C,6", ",B,6")
        third = capture(self.data, r3, previous=r2)
        self.assertEqual(third["outcome"], "match")
        self.assertEqual(third["previous"], second["run_id"])
        self.assertEqual(read(r3, "changes.json")["changed_inputs"], ["observed.csv"])
        self.assertEqual(verify_bundle(r3, previous=r2)["outcome"], "match")
        with self.assertRaises(InputError):
            verify_bundle(r3, previous=r1)
        dest = self.root / "notes"
        decision = record_review(
            r1,
            dest,
            issue=records[0]["id"],
            owner="warehouse",
            reviewer="controller",
            decision="request_correction",
            reason="Check destination slip",
            retest=r2,
        )
        self.assertEqual(decision["retest_id"], second["run_id"])
        self.assertEqual(saved, inventory(r1))
        self.assertEqual(len(list(dest.glob("*.json"))), 1)
        copytree(r2, self.root / "another location")
        self.assertEqual(verify_bundle(self.root / "another location"), second)

    def test_tamper_and_destination_safety(self):
        from erp_reconcile import capture, verify_bundle

        out = self.root / "run"
        with self.assertRaises(InputError):
            capture(self.data, self.data / "nested")
        self.assertFalse((self.data / "nested").exists())
        capture(self.data, out)
        for path in (
            out / "inputs" / "observed.csv",
            out / "report.json",
            out / "review.html",
            out / "proof.json",
        ):
            data = path.read_bytes()
            with self.subTest(name=path.name):
                path.write_bytes(data + b" ")
                with self.assertRaises(InputError):
                    verify_bundle(out)
                path.write_bytes(data)
        (out / "extra.csv").write_text("extra", encoding="utf-8")
        with self.assertRaises(InputError):
            verify_bundle(out)

    def test_no_green_when_authority_or_evidence_missing(self):
        from erp_reconcile import capture

        corrected(self.data)
        (self.data / "authority.json").unlink()
        out = self.root / "unverified"
        proof = capture(self.data, out)
        self.assertEqual(proof["outcome"], "incomplete")
        self.assertIn("incomplete", (out / "review.html").read_text(encoding="utf-8").lower())
        self.assertNotIn("class='good'>Match", (out / "review.html").read_text(encoding="utf-8"))
        self.assertIn("Stock views agree", (out / "review.html").read_text(encoding="utf-8"))

    def test_html_and_spreadsheet_safe_data(self):
        from erp_reconcile import capture

        for path in (
            "manifest.json",
            "authority.json",
            "source.csv",
            "opening.csv",
            "observed.csv",
            "target.csv",
        ):
            edit(self.data, path, "0007", "=1+2<script>")
        out = self.root / "escaped"
        capture(self.data, out)
        self.assertNotIn("=1+2<script>", (out / "review.html").read_text(encoding="utf-8"))
        with (out / "exceptions.csv").open(encoding="utf-8", newline="") as f:
            row = next(csv.DictReader(f))
            self.assertEqual(row["part"], "'=1+2<script>")

    def test_incompatible_retest_scope(self):
        from erp_reconcile import capture

        out = self.root / "base"
        capture(self.data, out)
        m = read(self.data)
        m["scope"] = "Second"
        write(self.data, m)
        with self.assertRaises(InputError):
            capture(self.data, self.root / "retest", previous=out)

    def test_control_cannot_disappear_from_clean_retest(self):
        from erp_reconcile import capture

        corrected(self.data)
        a = read(self.data, "authority.json")
        a["expected_close"] = {"0007": [{"lot": "L1", "location": "A", "ea": "24"}]}
        write(self.data, a, "authority.json")
        base = self.root / "base"
        proof = capture(self.data, base)
        self.assertEqual(proof["outcome"], "review")
        finding = read(base, "report.json")["parts"][0]["control_differences"][0]
        self.assertIn("source.csv#record=2&lines=2-3", finding["origins"]["source"])
        self.assertEqual(finding["origin"], "authority.json#/expected_close/0007/0")
        del a["expected_close"]
        write(self.data, a, "authority.json")
        with self.assertRaisesRegex(InputError, "control"):
            capture(self.data, self.root / "retest", previous=base)

    def test_one_receipt_line_cannot_be_silently_removed_from_a_retest(self):
        from erp_reconcile import capture
        from tests.test_exports import ROOT

        other = self.root / "workflow"
        copytree(ROOT / "samples" / "workflow", other)
        base = self.root / "old"
        capture(other, base)
        m = read(other)
        m["operations_ids"].remove("PO-1/1")
        write(other, m)
        doc = read(other, "operations.json")
        doc["purchases"].pop(0)
        write(other, doc, "operations.json")
        with self.assertRaisesRegex(InputError, "scope"):
            capture(other, self.root / "retest", previous=base)

    def test_integrity_of_external_dispositions(self):
        from erp_reconcile import capture, read_reviews, record_review

        base = self.root / "original"
        notes = self.root / "review"
        capture(self.data, base)
        note = record_review(
            base,
            notes,
            issue="F0001",
            owner="stock",
            reviewer="control",
            decision="investigate",
            reason="Compare against dispatch ticket",
        )
        self.assertEqual(read_reviews(base, notes), [note])
        file = next(notes.iterdir())
        file.write_bytes(file.read_bytes().replace(b"stock", b"purchasing"))
        with self.assertRaises(InputError):
            read_reviews(base, notes)
