import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from erp_reconcile import InputError, reconcile

ROOT = Path(__file__).resolve().parents[1]
T = "2027-02-01T12:00:00Z"
LATE = "2027-02-01T12:00:01Z"


def fixture(n):
    return json.loads(next((ROOT / "examples").glob(f"{n:02d}-*/input.json")).read_bytes())


def move(name, src="A", dst="B", qty=3, lot="L", at=T, unit="EA"):
    return dict(event=name, lot=lot, at=at, qty=qty, unit=unit, **{"from": src, "to": dst})


def bal(where="A", ea=3, lot="L"):
    return dict(lot=lot, location=where, ea=ea)


def packet(**edits):
    return dict(
        dict(
            part="007",
            cutoff=T,
            units={"EA": 1},
            opening=[bal()],
            source=[move("X")],
            target=[move("X")],
            observed=[bal("B")],
        ),
        **edits,
    )


class ContractTests(unittest.TestCase):
    def test_all_supplied_answers_exact_and_immutable(self):
        import verify

        for folder in sorted((ROOT / "examples").iterdir()):
            with self.subTest(name=folder.name):
                data = verify.parse_file(folder / "input.json")
                saved = copy.deepcopy(data)
                verify.compare(
                    verify.parse_file(ROOT / "expected" / (folder.name + ".json")),
                    reconcile(data).to_dict(),
                )
                self.assertEqual(saved, data)

    def test_cli_uses_only_input_and_no_name(self):
        with tempfile.TemporaryDirectory(prefix="space and é ") as directory:
            file = Path(directory) / "input.json"
            data = json.dumps(dict(fixture(1), part="材-0007")).encode("utf-8-sig")
            file.write_bytes(data)
            cmd = [sys.executable, str(ROOT / "app.py"), directory]
            run = subprocess.run(cmd, cwd=directory, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)["part"], "材-0007")
            self.assertEqual(file.read_bytes(), data)
            self.assertEqual(list(Path(directory).iterdir()), [file])
            file.write_text('{"part":"0","part":"00"}', encoding="utf-8")
            run = subprocess.run(cmd, capture_output=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(run.stdout, b"")
            self.assertIn(b"duplicate JSON key", run.stderr)

    def test_exact_cutoff_and_one_second_later(self):
        after = move("X", at=LATE)
        p = packet(source=[after], target=[after.copy()], observed=[bal()])
        self.assertEqual(reconcile(p).status, "match")
        p["source"][0]["at"] = T
        p["target"][0]["at"] = T
        result = reconcile(p)
        self.assertEqual(
            [(d.expected_ea, d.replayed_ea, d.observed_ea) for d in result.differences],
            [(0, 0, 3), (3, 3, 0)],
        )
        p["observed"] = [bal("B")]
        self.assertEqual(reconcile(p).status, "match")

    def test_two_lots_two_bins_margins_hide_swap(self):
        a = move("in1", None, "A", 4, "1")
        b = move("in2", None, "B", 4, "2")
        p = packet(
            opening=[],
            source=[b, a],
            target=[dict(a, to="B"), dict(b, to="A")],
            observed=[bal("B", 4, "1"), bal("A", 4, "2")],
        )
        r = reconcile(p)
        self.assertEqual(r.first_divergence, "in1")
        self.assertEqual(
            [(d.lot, d.location, d.expected_ea, d.observed_ea) for d in r.differences],
            [("1", "A", 4, 0), ("1", "B", 0, 4), ("2", "A", 0, 4), ("2", "B", 4, 0)],
        )
        self.assertEqual(r.expected_total_ea, r.observed_total_ea)

    def test_ordered_comparison_detects_additions_and_earlier_key(self):
        for names, others, expected in [
            (["A", "Z"], ["A", "M"], "M"),
            (["A"], ["B"], "A"),
            (["X"], [], "X"),
            ([], ["X"], "X"),
            (["Z", "A"], ["A"], "Z"),
        ]:
            with self.subTest(names=names, others=others):
                r = reconcile(packet(source=list(map(move, names)), target=list(map(move, others))))
                self.assertEqual(r.first_divergence, expected)
        self.assertEqual(
            reconcile(packet(target=[move("X", at="2027-02-01T11:59:59Z")])).first_divergence, "X"
        )

    def test_known_empty_absent_and_zero(self):
        p = packet(opening=[], source=[], target=[], observed=[bal(ea=0)])
        self.assertEqual(reconcile(p).status, "match")
        self.assertEqual(reconcile(dict(p, target=None)).status, "snapshot_only")
        self.assertEqual(reconcile(packet(target=[])).status, "review")

    def test_unknown_precedence_excludes_late(self):
        p = packet(
            source=[move("Z", unit="BAD"), move("A", unit="BAD")], target=[move("0", unit="BAD")]
        )
        self.assertEqual(
            reconcile(p).to_dict(),
            dict(status="invalid", code="unknown_unit", side="source", event="A"),
        )
        self.assertEqual(
            reconcile(packet(source=[move("X"), move("Z", at=LATE, unit="BAD")])).status, "match"
        )

    def test_malformed_inputs_rejected(self):
        for change in [
            dict(part=7),
            dict(opening=[bal(), bal()]),
            dict(observed=[bal(), bal()]),
            dict(source=[move("A"), move("A")]),
            dict(target=[move("X", None, None)]),
            dict(cutoff="2027-02-29T12:00:00Z"),
            dict(cutoff="2027-02-01T12:00:00.0Z"),
            dict(units={"EA": True}),
            dict(target=[move("X", qty=0)]),
            dict(source=[move("X", qty=True)]),
            dict(opening=[bal(ea=1.0)]),
        ]:
            with self.subTest(change=change), self.assertRaises(InputError):
                reconcile(packet(**change))
