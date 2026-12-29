import copy
import unittest

from erp_reconcile import explain, reconcile
from qa.cases import cases


class InventoryOracles(unittest.TestCase):
    def test_independent_event_identity_and_physical_sources(self):
        from qa.heldout import HISTORIES, PARTS, evaluate

        checks = evaluate(
            [(PARTS[2], 12, h, "split", reverse) for h in HISTORIES for reverse in (False, True)]
        )
        self.assertEqual(checks["multiline"], 12)
        self.assertEqual(checks["supported_events"], 8)
        self.assertEqual(checks["snapshot_only"], 2)
        self.assertEqual(checks["review"], 10)

    def test_owner_answers_under_blind_relabel_and_scaling(self):
        from qa.conformance import owner_variations

        observed = owner_variations(40, 1711)
        self.assertEqual(
            observed,
            dict(
                cases=320,
                review=200,
                match=40,
                invalid=40,
                snapshot_only=40,
                first_events=160,
                false_passes=0,
                unsupported_events=0,
            ),
        )

    def test_totals_only_control_at_the_original_boundary(self):
        import json
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        cases = {
            path.stem: json.loads(path.read_bytes()) for path in (root / "expected").glob("*.json")
        }
        flagged = {name: r for name, r in cases.items() if r["status"] == "review"}
        self.assertEqual(len(flagged), 5)
        self.assertEqual(sum(r["first_divergence"] is not None for r in flagged.values()), 4)
        self.assertEqual(
            {name for name, r in flagged.items() if r["expected_total_ea"] == r["observed_total_ea"]},
            {"01-wrong-bin", "07-error-reversed", "08-lot-swap"},
        )

    def test_256_hand_derived_expectations(self):
        from qa.conformance import event_pair

        observed = []
        for i, item in enumerate(cases()):
            with self.subTest(i=i):
                packet = copy.deepcopy(item.packet)
                actual = reconcile(packet)
                self.assertEqual(item.expected, actual.to_dict())
                self.assertEqual(item.packet, packet)
                report = explain(packet)
                self.assertEqual(report["first"], event_pair(item))
                observed.append(actual.status)
        self.assertEqual(len(observed), 256)
        self.assertEqual(observed.count("match"), 48)
        self.assertEqual(observed.count("snapshot_only"), 32)
