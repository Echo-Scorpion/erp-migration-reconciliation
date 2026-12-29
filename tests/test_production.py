import tempfile
import unittest
from pathlib import Path
from shutil import copytree

from erp_reconcile import capture, compare_exports, verify_bundle
from tests.test_exports import ROOT, edit, read, write


class ProductionTests(unittest.TestCase):
    def test_retest_cannot_expand_an_existing_bill_of_materials(self):
        from erp_reconcile import InputError

        # Another component already exists in stock, with its own issue. The original
        # work order does not authorize using it, even though both journals agree.
        manifest = read(self.data)
        manifest["parts"]["AUX"] = dict(
            scale=0, units={"EA": 1}, lots=["LA"], locations=["Floor", "Shop"]
        )
        auth = read(self.data, "authority.json")
        auth["units"]["AUX"] = {"EA": 1}
        write(self.data, auth, "authority.json")
        stage, issue = "2027-01-14T08:55:00Z", "2027-01-14T09:01:00Z"
        for side, lines in {
            "opening": ["AUX,LA,Floor,1"],
            "source": [
                f"AS,AUX,LA,Floor,Shop,1,EA,terms-17,{stage}",
                f"AU,AUX,LA,Shop,,1,EA,terms-17,{issue}",
            ],
            "target": [f"AUX,AS,{stage},LA,Floor,Shop,1,EA", f"AUX,AU,{issue},LA,Shop,,1,EA"],
        }.items():
            with (self.data / (side + ".csv")).open("a", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            manifest["files"][side]["rows"] += len(lines)
        write(self.data, manifest)
        original = self.root / "original"
        self.assertEqual(capture(self.data, original)["outcome"], "match")
        self.job["materials"].append(
            dict(
                part="AUX",
                per_output="1",
                wip="Shop",
                staged=[dict(event="AS", ea="1", at=stage, lot="LA", location="Floor")],
                consumed=[dict(event="AU", ea="1", at=issue, lot="LA")],
                scrap=[],
                observed=dict(staged="1", consumed="1", scrap="0", wip="0"),
            )
        )
        self.output["inputs"].append(dict(part="AUX", event="AU"))
        self.run_orders("match")
        with self.assertRaisesRegex(InputError, "WO-1"):
            capture(self.data, self.root / "replacement", previous=original)
        updated = self.root / "new-baseline"
        self.assertEqual(capture(self.data, updated)["outcome"], "match")
        self.job["materials"].reverse()
        self.run_orders("match")
        retest = self.root / "reordered"
        self.assertEqual(
            capture(self.data, retest, previous=updated), verify_bundle(retest, previous=updated)
        )

    def test_a_changed_bill_of_materials_is_a_new_control(self):
        from erp_reconcile import InputError

        self.material["per_output"] = "3"
        self.run_orders("review")
        base = self.root / "baseline"
        capture(self.data, base)
        self.material["per_output"] = "2"
        self.run_orders("match")
        with self.assertRaisesRegex(InputError, "WO-1"):
            capture(self.data, self.root / "edited", previous=base)

    def test_invalid_journal_cannot_erase_the_original_order_controls(self):
        from erp_reconcile import InputError

        self.material["per_output"] = "3"
        self.ops["purchases"][0]["observed"]["accepted"] = None
        target = self.data / "target.csv"
        saved = target.read_bytes()
        edit(self.data, "target.csv", ",ST1,", ",D1,")
        invalid = self.run_orders("invalid")
        self.assertIn("duplicate", str(invalid["issues"]))
        parent = self.root / "rejected"
        self.assertEqual(capture(self.data, parent), verify_bundle(parent))
        target.write_bytes(saved)
        self.ops["purchases"][0]["observed"]["accepted"] = "75"
        self.material["per_output"] = "2"
        self.run_orders("match")
        with self.assertRaisesRegex(InputError, "WO-1"):
            capture(self.data, self.root / "other-bom", previous=parent)
        self.material["per_output"] = "3.0"
        self.run_orders("review")
        corrected = self.root / "new-export"
        proof = capture(self.data, corrected, previous=parent)
        self.assertEqual(proof, verify_bundle(corrected, previous=parent))

    def test_unknown_order_population_cannot_gain_redrawn_orders(self):
        from erp_reconcile import InputError

        manifest = read(self.data)
        del manifest["operations_ids"]
        write(self.data, manifest)
        self.run_orders("incomplete")
        before = self.root / "unknown"
        capture(self.data, before)
        empty = dict(
            received="0", accepted="0", rejected="0", returned="0", quarantine="0", outstanding="1"
        )
        self.ops["purchases"].append(
            dict(
                id="PO-3/1",
                part="0007",
                ordered_ea="1",
                returns_reopen=False,
                receipts=[],
                changes=[],
                observed=empty,
            )
        )
        self.run_orders("incomplete")
        with self.assertRaisesRegex(InputError, "scope"):
            capture(self.data, self.root / "expanded", previous=before)

    def test_unreadable_original_terms_require_a_separate_baseline(self):
        from erp_reconcile import InputError

        self.material["per_output"] = "unreadable"
        bad = self.run_orders("invalid")
        self.assertNotIn("retained_orders", bad)
        before = self.root / "unknown-terms"
        capture(self.data, before)
        self.material["per_output"] = "2"
        self.run_orders("match")
        with self.assertRaisesRegex(InputError, "controls"):
            capture(self.data, self.root / "retold", previous=before)
        self.assertEqual(capture(self.data, self.root / "fresh")["outcome"], "match")

    def test_receipts_cannot_disappear_from_a_retest(self):
        from erp_reconcile import InputError

        original = self.ops["recoveries"]
        self.ops["recoveries"] = []
        self.run_orders("incomplete")
        base = self.root / "base"
        capture(self.data, base)
        line = self.ops["purchases"][1]
        receipts = line["receipts"]
        line["receipts"] = []
        line["observed"].update(received="0", accepted="0", outstanding="6")
        self.run_orders("match")  # The separate stock journals still agree internally.
        with self.assertRaisesRegex(InputError, "PO-2/1"):
            capture(self.data, self.root / "removed", previous=base)
        line["receipts"] = receipts
        line["observed"].update(received="6", accepted="6", outstanding="0")
        line["ordered_ea"] = "6.000"
        self.ops["recoveries"] = original
        self.run_orders("match")
        retest = self.root / "resolved"
        self.assertEqual(
            capture(self.data, retest, previous=base), verify_bundle(retest, previous=base)
        )

    def test_future_legs_retain_their_terms_without_posting_to_stock(self):
        from erp_reconcile import InputError

        future = self.ops["transfers"][0]["receipts"][1]
        base = self.root / "base"
        self.assertEqual(capture(self.data, base)["outcome"], "match")
        future["ea"] = "2.000"
        self.run_orders("match")
        reformat = self.root / "reformatted"
        self.assertEqual(capture(self.data, reformat, previous=base)["outcome"], "match")
        future["ea"] = "200"
        report = self.run_orders("match")
        self.assertEqual(report["operations"]["records"][0]["expected"]["in_transit"], 2)
        with self.assertRaisesRegex(InputError, "TX-1"):
            capture(self.data, self.root / "altered", previous=base)

    def test_retest_keeps_scheduled_input_and_receipt_identities(self):
        from erp_reconcile import InputError

        later = "2027-01-16T10:00:00Z"
        inputs = [dict(part="0007", event="USE2")]
        output = dict(self.output, event="MAKE2", at=later, inputs=inputs)
        self.job["outputs"].append(output)
        line = self.ops["purchases"][0]
        later_leg = dict(
            line["receipts"][0],
            event="G2",
            at=later,
            request="FUTURE",
            unit_revision="future-terms",
            unit="CRATE",
        )
        line["receipts"].append(later_leg)
        self.run_orders("match")
        base = self.root / "scheduled"
        capture(self.data, base)
        output["inputs"] = []
        self.run_orders("match")
        with self.assertRaisesRegex(InputError, "WO-1"):
            capture(self.data, self.root / "dropped", previous=base)
        output["inputs"] = inputs
        later_leg["request"] = "NEW"
        self.run_orders("match")
        with self.assertRaisesRegex(InputError, "PO-1/1"):
            capture(self.data, self.root / "substituted", previous=base)

    def test_future_output_cannot_reuse_an_issue(self):
        scheduled = dict(self.output, event="MAKE2", at="2027-01-16T09:00:00Z")
        self.job["outputs"].append(scheduled)
        for _ in range(2):
            invalid = self.run_orders("invalid")
            self.assertIn("already allocated", str(invalid["issues"]))
            self.assertIn("USE1", str(invalid["issues"]))
            self.job["outputs"].reverse()
        scheduled["inputs"] = [dict(part="0007", event="USE2")]
        self.run_orders("match")
        original = self.root / "original"
        capture(self.data, original)
        scheduled["inputs"] *= 2
        invalid = self.run_orders("invalid")
        self.assertIn("already allocated", str(invalid["issues"]))
        self.assertIn("USE2", str(invalid["issues"]))
        rejected = self.root / "rejected"
        self.assertEqual(capture(self.data, rejected), verify_bundle(rejected))

    def test_scheduled_allocation_cannot_relabel_staging_as_consumption(self):
        future = dict(self.output, event="MAKE2", at="2027-01-14T10:00:01Z", inputs=[])
        self.job["outputs"].append(future)
        self.run_orders("match")
        before = self.root / "before"
        capture(self.data, before)
        future["inputs"].append(dict(part="0007", event="ST1"))
        report = self.run_orders("review")
        (error,) = report["operations"]["findings"]
        self.assertEqual((error["code"], error["event"]), ("incompatible_input", "MAKE2"))
        self.assertIn("ST1", error["detail"])
        self.assertIn("operations.json#/production/0/materials/0/staged/0", error["origins"])
        self.assertIn("operations.json#/production/0/outputs/1/inputs/0", error["origins"])
        for side in ("source", "target"):
            self.assertIn(f"{side}.csv#record=7&lines=7", error["origins"])
        after = self.root / "after"
        self.assertEqual(
            capture(self.data, after, previous=before), verify_bundle(after, previous=before)
        )
        (change,) = read(after, "changes.json")["findings"]
        self.assertEqual((change["document"], change["comparison"]), ("WO-1", "new"))
        self.assertIn("Investigate differences", (after / "review.html").read_text(encoding="utf-8"))

    def test_incompatible_input_cannot_suppress_a_supported_shortage(self):
        self.material["per_output"] = "3"
        self.output["inputs"].append(dict(part="0007", event="ST1"))
        report = self.run_orders("review")
        self.assertEqual(
            {f["code"] for f in report["operations"]["findings"]},
            {"incompatible_input", "bom_consumption"},
        )
        self.assertTrue(all(r["decision"]["status"] == "match" for r in report["parts"]))
        self.output["inputs"][-1]["event"] = "NOT-YET-EXPORTED"
        self.assertFalse(self.run_orders("incomplete")["operations"]["findings"])

    def test_future_and_current_output_require_a_listed_component(self):
        item = dict(part="FG", event="MISSING")
        self.output["inputs"].append(item)
        for when in (self.output["at"], "2027-01-16T09:00:00Z"):
            self.output["at"] = when
            for part in ("FG", "NEVER-DECLARED"):
                item["part"] = part
                invalid = self.run_orders("invalid")
                self.assertIn("bill of materials", str(invalid["issues"]))
                self.assertIn("/outputs/0/inputs/1", str(invalid["issues"]))

    def test_later_order_cannot_own_an_earlier_orders_issue(self):
        m = read(self.data)
        m["operations_ids"].append("WO-2")
        write(self.data, m)
        self.material["per_output"] = "3"
        self.output["inputs"].append(dict(part="0007", event="OTHER"))
        # A scheduled issue exists but is explicitly committed to another work order.
        other = dict(self.material["consumed"][0], event="OTHER", at="2027-01-16T09:00:00Z")
        empty = dict(staged="0", consumed="0", scrap="0", wip="0")
        component = dict(self.material, staged=[], consumed=[other], scrap=[], observed=empty)
        self.ops["production"].append(
            dict(
                self.job,
                id="WO-2",
                materials=[component],
                outputs=[],
                observed=dict(produced="0", remaining="2"),
            )
        )
        for _ in range(2):
            report = self.run_orders("review")
            self.assertEqual(
                {(f["code"], f["document"]) for f in report["operations"]["findings"]},
                {("incompatible_input", "WO-1"), ("bom_consumption", "WO-1")},
            )
            self.ops["production"].reverse()

    def test_unknown_future_issue_does_not_override_known_stock_evidence(self):
        line = self.ops["purchases"][0]
        line["receipts"].pop(0)
        line["observed"].update(received="5", accepted="0", outstanding="95")
        assignment = dict(part="0007", event="UNOBSERVED")
        self.job["outputs"].append(
            dict(self.output, event="MAKE2", at="2027-01-16T09:00:00Z", inputs=[assignment])
        )
        self.run_orders("match")
        assignment["event"] = "P1"
        report = self.run_orders("review")
        self.assertEqual(
            {f["code"] for f in report["operations"]["findings"]},
            {"source_input", "target_input"},
        )
        for finding in report["operations"]["findings"]:
            self.assertIn("P1", finding["detail"])
            self.assertIn(".csv#record=", str(finding["origins"]))

    def test_absent_consumption_ticket_preserves_late_journal_evidence(self):
        self.material["consumed"].clear()
        self.material["observed"].update(consumed="0", wip="3")
        for name in ("source.csv", "target.csv"):
            edit(self.data, name, "T09:20:00Z", "T09:59:00Z")
        report = self.run_orders("incomplete")
        codes = {f["code"] for f in report["operations"]["findings"]}
        self.assertEqual(codes, {"wip_stock", "source_input", "target_input"})
        self.assertIn("USE1", str(report["issues"]))
        self.assertTrue(all(r["decision"]["status"] == "match" for r in report["parts"]))
        manifest = read(self.data)
        manifest["files"]["target"]["complete"] = False
        write(self.data, manifest)
        report = self.run_orders("incomplete")
        codes = {f["code"] for f in report["operations"]["findings"]}
        self.assertEqual(codes, {"wip_stock", "source_input"})
        self.assertTrue(all(not r["first"] for r in report["parts"]))

    def test_known_issue_without_a_ticket_stays_unproven_for_a_future_output(self):
        self.material["consumed"].clear()
        self.material["observed"].update(consumed="0", wip="3")
        self.output["at"] = "2027-01-16T09:00:00Z"
        self.job["observed"].update(produced="0", remaining="2")
        report = self.run_orders("incomplete")
        self.assertIn("Missing consumption ticket for posted issue USE1", str(report["issues"]))
        self.assertEqual(report["operations"]["records"][-1]["genealogy"], [])

    def test_output_before_scheduled_consumption_keeps_both_times(self):
        self.material["consumed"].append(
            dict(self.material["consumed"][0], event="USE2", at="2027-01-16T09:00:00Z")
        )
        self.output["inputs"].append(dict(part="0007", event="USE2"))
        report = self.run_orders("incomplete")
        self.assertEqual(report["agreement"], "different")
        self.assertIn("USE2", str(report["issues"]))
        order = report["operations"]["records"][-1]
        self.assertEqual(order["materials"][0]["expected"]["consumed"], 2)
        (finding,) = report["operations"]["findings"]
        self.assertEqual((finding["code"], finding["event"]), ("output_before_consumption", "MAKE1"))
        self.assertIn("operations.json#/production/0/materials/0/consumed/1", finding["origins"])
        self.assertIn("operations.json#/production/0/outputs/0", finding["origins"])

    def test_scheduled_output_reserves_its_issue_without_counting_output(self):
        self._split_output(["0.5", "0.5", "0.5", "0.5"])
        self.job["outputs"].insert(
            0,
            dict(
                self.output,
                event="MAKE3",
                at="2027-01-16T09:00:00Z",
                inputs=[dict(part="0007", event="USE4")],
            ),
        )
        report = self.run_orders("incomplete")
        self.assertEqual(report["agreement"], "different")
        order = report["operations"]["records"][-1]
        self.assertEqual(order["expected"]["produced"], 10)
        self.assertEqual(len(order["genealogy"]), 2)
        self.assertIn("USE4 is scheduled after cutoff", str(report["issues"]))
        (finding,) = report["operations"]["findings"]
        self.assertEqual(finding["code"], "bom_consumption")

    def test_overreceipt_cannot_be_silenced_by_changing_authorization(self):
        from erp_reconcile import InputError

        line = self.ops["purchases"][1]
        line["ordered_ea"] = "5"
        self.run_orders("review")
        base = self.root / "base"
        capture(self.data, base)
        line["ordered_ea"] = "6"
        self.run_orders("match")
        with self.assertRaisesRegex(InputError, "PO-2/1"):
            capture(self.data, self.root / "removed", previous=base)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "workflow"
        copytree(ROOT / "samples" / "workflow", self.data)
        self.ops = read(self.data, "operations.json")
        self.job = self.ops["production"][0]
        self.material = self.job["materials"][0]
        self.output = self.job["outputs"][0]

    def run_orders(self, wanted):
        write(self.data, self.ops, "operations.json")
        report = compare_exports(self.data)
        self.assertEqual(report["outcome"], wanted, report["issues"])
        self.assertEqual(compare_exports(self.data, engine="sqlite"), report)
        return report

    def test_one_frozen_physical_chain(self):
        r = self.run_orders("match")
        self.assertEqual(
            [(p["decision"]["part"], p["decision"]["observed_total_ea"]) for p in r["parts"]],
            [("0007", 84), ("FG", 1)],
        )
        transfer, po, interrupted, job = r["operations"]["records"]
        self.assertEqual(transfer["expected"]["in_transit"], 2)
        self.assertEqual(po["expected"]["accepted"], 75)
        self.assertEqual(interrupted["receipts"][0]["resolution"], "observed_once")
        self.assertEqual(job["expected"], {"produced": 1, "remaining": 1})
        self.assertEqual(
            job["materials"][0]["expected"], {"staged": 4, "consumed": 2, "scrap": 1, "wip": 1}
        )
        (link,) = job["genealogy"]
        self.assertEqual((link["event"], link["lot"], link["ea"]), ("MAKE1", "OUT-1", 1))
        (leg,) = link["inputs"]
        self.assertEqual((leg["part"], leg["lot"], leg["ea"], leg["event"]), ("0007", "L2", 2, "USE1"))
        run = self.root / "run"
        self.assertEqual(capture(self.data, run), verify_bundle(run))
        html = (run / "review.html").read_text(encoding="utf-8")
        self.assertIn("Finished lot genealogy", html)
        self.assertIn("USE1", html)
        self.assertIn("MAKE1", html)
        self.assertIn("OUT-1", html)
        self.assertIn("K-3", html)
        self.assertIn("observed once", html)
        self.assertIn("target.csv#record=4", html)

    def test_bom_error_despite_perfect_stock(self):
        self.material["per_output"] = "3"
        r = self.run_orders("review")
        self.assertTrue(all(p["decision"]["status"] == "match" for p in r["parts"]))
        (err,) = r["operations"]["findings"]
        self.assertEqual(err["code"], "bom_consumption")
        self.assertIn("operations.json#/production/0/materials/0/per_output", err["origins"])
        self.assertIn("source.csv#record=8&lines=8", err["origins"])

    def test_missing_stock_feed_preserves_independent_document_discrepancy(self):
        self.ops["purchases"][0]["observed"]["accepted"] = "80"
        for role in ("observed", "opening", "source", "target"):
            m = read(self.data)
            m["files"][role]["complete"] = False
            write(self.data, m)
            r = self.run_orders("incomplete")
            self.assertEqual(r["agreement"], "different")
            (finding,) = r["operations"]["findings"]
            self.assertEqual((finding["code"], finding["document"]), ("accepted", "PO-1/1"))
            self.assertFalse(any(ref.startswith(role + ".csv") for ref in finding["origins"]))
            run = self.root / role
            self.assertEqual(capture(self.data, run), verify_bundle(run))
            self.assertIn("accepted expected 75 EA", (run / "review.html").read_text(encoding="utf-8"))

    def test_unlinked_issue_can_cover_an_apparent_shortage(self):
        self.material["per_output"] = "3"
        self.material["consumed"].append(
            {"event": "USE2", "lot": "L2", "at": "2027-01-14T09:21:00Z", "ea": "1"}
        )
        self.material["observed"].update(consumed="3", wip="0")
        m = read(self.data)
        for name, line in (
            ("source", "USE2,0007,L2,South/WIP,,1,EA,terms-17,2027-01-14T09:21:00Z"),
            ("target", "0007,USE2,2027-01-14T09:21:00Z,L2,South/WIP,,1,EA"),
        ):
            p = self.data / (name + ".csv")
            p.write_text(p.read_text(encoding="utf-8").rstrip() + "\n" + line + "\n", encoding="utf-8")
            m["files"][name]["rows"] += 1
        write(self.data, m)
        edit(self.data, "observed.csv", "South/WIP,1", "South/WIP,0")
        rules = read(self.data, "authority.json")
        next(r for r in rules["expected_close"]["0007"] if r["location"] == "South/WIP")["ea"] = "0"
        write(self.data, rules, "authority.json")
        gap = self.run_orders("incomplete")
        self.assertIn("USE2", str(gap["issues"]))
        self.assertEqual(gap["operations"]["findings"], [])
        before = self.root / "gap"
        capture(self.data, before)
        self.output["inputs"].append(dict(part="0007", event="USE2"))
        self.run_orders("match")
        after = self.root / "assigned"
        self.assertEqual(
            capture(self.data, after, previous=before), verify_bundle(after, previous=before)
        )

    def test_incomplete_genealogy_can_still_prove_excess(self):
        self.material["per_output"] = "1"
        self.output["inputs"].append({"part": "0007", "event": "UNSEEN"})
        r = self.run_orders("incomplete")
        self.assertIn("UNSEEN", str(r["issues"]))
        self.assertEqual([f["code"] for f in r["operations"]["findings"]], ["bom_consumption"])

    def test_headline_asks_for_both_investigation_and_missing_evidence(self):
        self.output["inputs"].append({"part": "0007", "event": "UNSEEN"})
        for rate, heading in [
            ("2", "Request missing evidence"),
            ("1", "Investigate differences and request missing evidence"),
        ]:
            self.material["per_output"] = rate
            self.run_orders("incomplete")
            run = self.root / rate
            self.assertEqual(capture(self.data, run), verify_bundle(run))
            text = (run / "review.html").read_text(encoding="utf-8")
            self.assertEqual(text.split("<h1>")[1].split("</h1>")[0], heading)

    def _split_output(self, issue_sizes):
        manifest = read(self.data)
        for part in ("0007", "FG"):
            manifest["parts"][part]["scale"] = 1
        template = self.material["consumed"][0]
        self.material["consumed"] = [
            dict(template, event=f"USE{i}", ea=q) for i, q in enumerate(issue_sizes, 1)
        ]
        self.job["outputs"] = [
            dict(self.output, event=f"MAKE{i}", ea="0.5", inputs=[dict(part="0007", event=f"USE{i}")])
            for i in (2, 1)
        ]
        for side in ("source", "target"):
            name = side + ".csv"
            lines = (self.data / name).read_text(encoding="utf-8").splitlines()
            for prefix, sizes, old in [("USE", issue_sizes, "2"), ("MAKE", ["0.5", "0.5"], "1")]:
                (original,) = (line for line in lines if f"{prefix}1," in line)
                replacements = [
                    original.replace(prefix + "1,", f"{prefix}{i},").replace(f",{old},EA", f",{qty},EA")
                    for i, qty in enumerate(sizes, 1)
                ]
                edit(self.data, name, original, "\n".join(replacements))
                manifest["files"][side]["rows"] += len(sizes) - 1
        write(self.data, manifest)

    def test_unassigned_quantity_cannot_cover_two_shortfalls(self):
        # Two half-unit outputs each need 1.5 EA. Both have 0.5 EA assigned.
        # Only 1 EA is unassigned. The deficient output cannot be identified.
        self._split_output(["0.5", "0.5", "1"])
        self.material["per_output"] = "3"
        report = self.run_orders("incomplete")
        self.assertEqual(report["agreement"], "different")
        (finding,) = report["operations"]["findings"]
        self.assertEqual((finding["code"], finding["document"]), ("bom_consumption", "WO-1"))
        self.assertNotIn("event", finding)
        self.assertIn("2 EA", finding["detail"])
        self.assertIn("1 EA", finding["detail"])
        self.assertIn("USE3", str(report["issues"]))

    def test_a_whole_issue_cannot_be_split_between_outputs(self):
        # A single 1 EA issue cannot be allocated to both half-EA shortfalls.
        self._split_output(["0.5", "0.5", "1"])
        report = self.run_orders("incomplete")
        self.assertEqual(report["agreement"], "different")
        (finding,) = report["operations"]["findings"]
        self.assertNotIn("event", finding)
        self.assertIn("2 outputs", finding["detail"])

    def test_enough_total_issues_but_no_whole_allocation(self):
        # The two residual needs are 0.6 each. No subset of 0.2 and 1 can fill either.
        self._split_output(["0.4", "0.4", "0.2", "1"])
        report = self.run_orders("incomplete")
        self.assertEqual(report["agreement"], "different")
        (finding,) = report["operations"]["findings"]
        self.assertEqual((finding["code"], finding["document"]), ("bom_consumption", "WO-1"))
        self.assertNotIn("event", finding)
        self.assertIn("USE3", str(report["issues"]))
        self.assertIn("USE4", str(report["issues"]))
        run = self.root / "unassignable"
        self.assertEqual(capture(self.data, run), verify_bundle(run))

    def test_no_issue_is_oversized_but_no_subset_fits(self):
        # Even the right number and total of small issues do not prove a valid assignment.
        self._split_output(["0.4"] * 5)
        report = self.run_orders("incomplete")
        self.assertEqual(report["agreement"], "different")
        (finding,) = report["operations"]["findings"]
        self.assertEqual(finding["code"], "bom_consumption")
        self.assertNotIn("event", finding)

    def test_multiple_issues_may_combine_for_one_output(self):
        self._split_output(["0.4", "0.4", "0.2", "0.2", "0.4", "0.4"])
        report = self.run_orders("incomplete")
        self.assertEqual(report["agreement"], "equal_where_observed")
        self.assertFalse(report["operations"]["findings"])
        for output, events in zip(
            self.job["outputs"], [("USE3", "USE5"), ("USE4", "USE6")], strict=True
        ):
            output["inputs"].extend(dict(part="0007", event=event) for event in events)
        self.run_orders("match")

    def test_no_links_can_conceal_a_whole_issue_contradiction(self):
        # Two one-piece requirements, two separate issue tickets, two pieces total.
        # Each ticket is indivisible. Neither possible assignment is correct.
        self._split_output(["0.9", "1.1"])
        for output in self.job["outputs"]:
            output["inputs"] = []
        report = self.run_orders("incomplete")
        self.assertEqual(report["agreement"], "different")
        self.assertEqual(len(report["operations"]["gaps"]), 4)
        (fault,) = report["operations"]["findings"]
        self.assertEqual((fault["code"], fault["document"]), ("bom_consumption", "WO-1"))
        self.assertNotIn("event", fault)
        for index in range(2):
            self.assertIn(
                f"operations.json#/production/0/materials/0/consumed/{index}", fault["origins"]
            )
            self.assertIn(f"operations.json#/production/0/outputs/{index}", fault["origins"])
        run = self.root / "missing-links"
        self.assertEqual(capture(self.data, run), verify_bundle(run))

    def test_complete_pool_with_no_links_can_still_be_feasible(self):
        self._split_output(["0.8", "0.7", "0.3", "0.2"])
        for output in self.job["outputs"]:
            output["inputs"] = []
        report = self.run_orders("incomplete")
        self.assertEqual(report["agreement"], "equal_where_observed")
        self.assertEqual(len(report["operations"]["gaps"]), 6)
        self.assertFalse(report["operations"]["findings"])

    def test_missing_proof_cannot_turn_zero_allocations_into_a_shortage(self):
        self._split_output(["0.9", "1.1"])
        for output in self.job["outputs"]:
            output["inputs"] = []
        self.ops["complete"] = False
        self.assertEqual(self.run_orders("incomplete")["agreement"], "equal_where_observed")
        self.ops["complete"] = True
        self.material["observed"]["consumed"] = None
        self.assertEqual(self.run_orders("incomplete")["agreement"], "equal_where_observed")

    def test_one_missing_link_cannot_double_count_a_shared_pool(self):
        # One shortfall is 1. The completely unlinked output needs 1.5.
        # The unassigned 0.5 and 1 issues can fill either gap alone.
        self._split_output(["0.5", "0.5", "1"])
        self.material["per_output"] = "3"
        self.job["outputs"][0]["inputs"] = []
        report = self.run_orders("incomplete")
        self.assertEqual(report["agreement"], "different")
        (fault,) = report["operations"]["findings"]
        self.assertEqual(fault["code"], "bom_consumption")
        self.assertNotIn("event", fault)

    def test_whole_issue_check_against_exhaustive_small_allocations(self):
        from itertools import product

        from erp_reconcile.production import _assignable

        # A third option leaves a receipt unassigned. Ties must precede the output.
        for issues in product(product((1, 2, 3, 4), (1, 2)), repeat=3):
            attainable = set()
            for owners in product((0, 1, 2), repeat=3):
                totals = [0, 0, 0]
                for (time, quantity), owner in zip(issues, owners, strict=True):
                    if owner and time >= 2 * owner:
                        break
                    totals[owner] += quantity
                else:
                    attainable.add(tuple(totals[1:]))
            for a, b in product((1, 2, 3), repeat=2):
                self.assertIs(_assignable([(2, a), (4, b)], issues), (a, b) in attainable, issues)

    def test_whole_issue_search_can_decline_a_large_ambiguous_problem(self):
        from erp_reconcile.production import _assignable

        self.assertIsNone(_assignable([(10, 1)] * 300, [(3, 1)] * 300))

    def test_whole_issue_search_handles_many_equivalent_assignments(self):
        from erp_reconcile.production import _assignable

        needs = [(deadline, 3) for deadline in range(6, 11)]
        self.assertIs(_assignable(needs, [(1, 1)] * 15), True)
        self.assertIs(_assignable(needs, [(1, 1)] * 9 + [(1, 6)]), False)
        # The available quantities fit exactly but the first output cannot wait.
        self.assertIs(_assignable(needs, [(3, 1)] * 2 + [(7, 1)] * 13), False)

    def test_distinct_unassigned_issues_leave_only_an_allocation_gap(self):
        self._split_output(["0.5"] * 4)
        report = self.run_orders("incomplete")
        self.assertEqual(report["agreement"], "equal_where_observed")
        self.assertFalse(report["operations"]["findings"])
        for output, event in zip(self.job["outputs"], ("USE3", "USE4"), strict=True):
            output["inputs"].append(dict(part="0007", event=event))
        self.run_orders("match")

    def test_genealogy_cannot_allocate_a_consumption_twice(self):
        self.output["inputs"] *= 2
        self.assertIn("already allocated", str(self.run_orders("invalid")["issues"]))

    def test_a_missing_issue_still_has_a_single_allocation_identity(self):
        missing = {"part": "0007", "event": "UNSEEN"}
        self.output["inputs"].append(missing)
        self.assertIn("UNSEEN", str(self.run_orders("incomplete")["issues"]))
        self.output["inputs"].append(missing.copy())
        rejected = self.run_orders("invalid")
        self.assertIn("already allocated", str(rejected["issues"]))
        self.assertIn("UNSEEN", str(rejected["issues"]))

    def test_an_issue_cannot_be_allocated_again_under_another_order(self):
        manifest = read(self.data)
        manifest["operations_ids"].append("WO-2")
        write(self.data, manifest)
        empty = dict(staged="0", consumed="0", scrap="0", wip="0")
        material = dict(self.material, staged=[], consumed=[], scrap=[], observed=empty)
        output = dict(self.output, event="MAKE2")
        self.ops["production"].append(dict(self.job, id="WO-2", materials=[material], outputs=[output]))
        for _ in range(2):
            rejected = self.run_orders("invalid")
            self.assertIn("already allocated", str(rejected["issues"]))
            self.assertIn("USE1", str(rejected["issues"]))
            self.ops["production"].reverse()

    def test_missing_trace_is_a_gap(self):
        self.output["inputs"] = []
        r = self.run_orders("incomplete")
        self.assertIn("genealogy", str(r["issues"]))
        self.assertFalse(r["operations"]["findings"])

    def test_incomplete_allocation_is_not_evidence_of_a_short_consumption(self):
        # Two units are traced and one issue lacks proof. The third unit is unknown.
        self.material["per_output"] = "3"
        self.output["inputs"].append({"part": "0007", "event": "UNSEEN"})
        r = self.run_orders("incomplete")
        self.assertIn("UNSEEN", str(r["issues"]))
        self.assertFalse(r["operations"]["findings"])
        self.assertEqual(r["agreement"], "equal_where_observed")

    def test_retest_never_pairs_findings_from_distinct_purchase_orders(self):
        first, second = self.ops["purchases"]
        first["observed"]["accepted"] = "76"
        self.run_orders("review")
        base = self.root / "original"
        capture(self.data, base)
        first["observed"]["accepted"] = "75"
        second["observed"]["accepted"] = "5"
        self.ops["purchases"].reverse()
        self.run_orders("review")
        child = self.root / "subsequent"
        proof = capture(self.data, child, previous=base)
        self.assertEqual(proof, verify_bundle(child, previous=base))
        changes = read(child, "changes.json")["findings"]
        self.assertEqual(
            [(row["comparison"], row["document"]) for row in changes],
            [("not_reported", "PO-1/1"), ("new", "PO-2/1")],
        )

    def test_missing_evidence_tracks_the_document_and_metric_across_reordering(self):
        first, second = self.ops["purchases"]
        first["observed"]["accepted"] = None
        self.run_orders("incomplete")
        before = self.root / "missing"
        capture(self.data, before)
        first["observed"]["accepted"] = "75"
        second["observed"]["accepted"] = None
        self.ops["purchases"].reverse()
        self.run_orders("incomplete")
        after = self.root / "moved"
        proof = capture(self.data, after, previous=before)
        self.assertEqual(proof, verify_bundle(after, previous=before))
        findings = read(after, "changes.json")["findings"]
        self.assertEqual(
            [(r["comparison"], r.get("document")) for r in findings],
            [("not_reported", "PO-1/1"), ("new", "PO-2/1")],
        )
        self.assertIn("PO-2/1", (after / "exceptions.csv").read_text(encoding="utf-8"))
        self.ops["purchases"].reverse()
        self.run_orders("incomplete")
        same = self.root / "reordered"
        capture(self.data, same, previous=after)
        (row,) = read(same, "changes.json")["findings"]
        self.assertEqual((row["document"], row["comparison"]), ("PO-2/1", "unchanged"))
        second["observed"].update(accepted="6", outstanding=None)
        self.run_orders("incomplete")
        other_metric = self.root / "different-metric"
        capture(self.data, other_metric, previous=same)
        self.assertEqual(
            [r["comparison"] for r in read(other_metric, "changes.json")["findings"]],
            ["not_reported", "new"],
        )

    def test_wip_and_scrap_have_separate_observations(self):
        self.material["observed"].update(wip="0", scrap="2")
        findings = self.run_orders("review")["operations"]["findings"]
        self.assertEqual({f["code"] for f in findings}, {"wip", "scrap"})

    def test_missing_transfer_in_a_full_journal(self):
        for name in ("source.csv", "target.csv"):
            edit(self.data, name, "ST1", "ST2")
        r = self.run_orders("review")
        self.assertEqual([x["code"] for x in r["operations"]["findings"]], ["source_leg", "target_leg"])

    def test_different_scales_for_components_and_output(self):
        m = read(self.data)
        m["parts"]["0007"]["scale"] = 3
        m["parts"]["FG"]["scale"] = 1
        write(self.data, m)
        r = self.run_orders("match")
        job = r["operations"]["records"][-1]
        self.assertEqual(job["expected"]["produced"], 10)
        self.assertEqual(job["materials"][0]["expected"]["consumed"], 2000)
        self.material["per_output"] = "3/2"
        self.assertEqual(
            self.run_orders("review")["operations"]["findings"][0]["code"], "bom_consumption"
        )
