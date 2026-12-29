"""Independent shipping tickets can disagree with two identical stock journals."""

from tests.test_exports import CUTOFF, BatchCase, edit, read, write

STAMP = "2027-01-14T09:00:00Z"
LATER = "2027-01-14T09:45:00Z"
NEXT = "2027-01-15T10:00:00Z"


class OperationsCase(BatchCase):
    def orders(self, **overrides):
        orders = dict(
            format="operations/1",
            revision="ops-19",
            scope="North",
            cutoff=CUTOFF,
            complete=True,
            transfers=[],
            purchases=[],
            production=[],
            recoveries=[],
        )
        orders.update(overrides)
        write(self.data, orders, "operations.json")
        m = read(self.data)
        m["operations_required"] = True
        m["operations_ids"] = [
            o["id"] for k in ("transfers", "purchases", "production") for o in orders[k]
        ]
        write(self.data, m)

    def journals(self, opening, moves, observed):
        m = read(self.data)
        for role, bins in [("opening", opening), ("observed", observed)]:
            (self.data / (role + ".csv")).write_text(
                "part,lot,location,ea\n" + "".join(f"0007,L1,{k},{n}\n" for k, n in bins.items()),
                encoding="utf-8",
            )
            m["files"][role]["rows"] = len(bins)
        for side in ("source", "target"):
            (self.data / (side + ".csv")).write_text(
                "event,part,lot,from,to,qty,unit,at\n"
                + "".join(f"{key},0007,L1,{src},{dst},{n},EA,{at}\n" for key, src, dst, n, at in moves),
                encoding="utf-8",
            )
            m["files"][side]["rows"] = len(moves)
        write(self.data, m)

    def check(self, outcome):
        r = self.compare(engine="sqlite")
        self.assertEqual(r, self.compare())
        self.assertEqual(r["outcome"], outcome, r.get("issues", []))
        return r


class TransferTests(OperationsCase):
    def test_both_journals_recognize_a_future_receipt_too_early(self):
        # The last receipt and a distinct return cancel each other in both books.
        # Transit, destination and unit totals therefore look perfect.
        self.journals(
            {"A": 24},
            [
                ("D1", "A", "TRANSIT", 6, STAMP),
                ("R1", "TRANSIT", "B", 4, LATER),
                ("R2", "TRANSIT", "B", 2, "2027-01-14T09:50:00Z"),
                ("R3", "B", "TRANSIT", 2, "2027-01-14T09:55:00Z"),
            ],
            {"A": 18, "B": 4, "TRANSIT": 2},
        )
        r = self.check("review")
        self.assertEqual(r["parts"][0]["decision"]["status"], "match")
        self.assertEqual(
            [f["code"] for f in r["operations"]["findings"]], ["source_early", "target_early"]
        )
        self.assertIsNone(r["parts"][0]["first"])

    def setUp(self):
        super().setUp()
        self.journals(
            {"A": 24},
            [
                ("D1", "A", "TRANSIT", 6, STAMP),
                ("R1", "TRANSIT", "B", 4, LATER),
                ("R2", "TRANSIT", "B", 2, NEXT),
            ],
            {"A": 18, "B": 4, "TRANSIT": 2},
        )
        self.transfer = {
            "id": "T/01",
            "part": "0007",
            "lot": "L1",
            "from": "A",
            "transit": "TRANSIT",
            "to": "B",
            "dispatch": {"event": "D1", "ea": "6", "at": STAMP},
            "receipts": [
                {"event": "R1", "ea": "4", "at": LATER},
                {"event": "R2", "ea": "2", "at": NEXT},
            ],
            "observed": {"shipped": "6", "received": "4", "in_transit": "2"},
        }
        self.orders(transfers=[self.transfer])

    def test_partial_receipt_transit_and_future_leg(self):
        report = self.check("match")
        (record,) = report["operations"]["records"]
        self.assertEqual(record["expected"], {"shipped": 6, "received": 4, "in_transit": 2})
        self.assertEqual(
            record["origins"],
            [
                "operations.json#/transfers/0",
                "source.csv#record=2&lines=2",
                "target.csv#record=2&lines=2",
                "source.csv#record=3&lines=3",
                "target.csv#record=3&lines=3",
            ],
        )
        self.assertEqual(report["counts"]["target"]["after_cutoff"], 1)

    def test_one_stock_mistake_shared_by_both_ledgers(self):
        for side in ("source", "target"):
            edit(self.data, side + ".csv", ",TRANSIT,B,", ",TRANSIT,C,")
        edit(self.data, "observed.csv", ",B,4", ",C,4")
        r = self.check("review")
        self.assertEqual(r["parts"][0]["decision"]["status"], "match")
        self.assertEqual(r["agreement"], "different")
        findings = r["operations"]["findings"]
        self.assertEqual([x["code"] for x in findings], ["source_leg", "target_leg"])
        self.assertEqual(findings[1]["event"], "R1")
        self.assertIn("target.csv#record=3&lines=3", findings[1]["origins"])
        self.assertIn("operations.json#/transfers/0/receipts/0", findings[1]["origins"])

    def test_order_control_and_stock_comparison_are_independent(self):
        self.transfer["observed"].update(received="6", in_transit="0")
        self.orders(transfers=[self.transfer])
        r = self.check("review")
        self.assertEqual([x["code"] for x in r["operations"]["findings"]], ["received", "in_transit"])
        self.assertIsNone(r["parts"][0]["first"])

    def test_missing_dispatch_or_missing_data(self):
        self.transfer["dispatch"]["at"] = NEXT
        self.orders(transfers=[self.transfer])
        r = self.check("review")
        self.assertIn("receipt_before_dispatch", str(r["operations"]["findings"]))
        self.orders(transfers=[self.transfer], complete=False)
        self.assertEqual(self.check("incomplete")["agreement"], "different")
        (self.data / "operations.json").unlink()
        self.check("incomplete")

    def test_omission_or_duplicate_order_is_never_a_match(self):
        doc = read(self.data, "operations.json")
        doc["transfers"] = []
        write(self.data, doc, "operations.json")
        self.check("incomplete")
        doc["transfers"] = [self.transfer, self.transfer]
        write(self.data, doc, "operations.json")
        self.check("invalid")

    def test_target_withheld_never_infers_missing_receipt(self):
        (self.data / "target.csv").unlink()
        r = self.check("incomplete")
        self.assertEqual(r["operations"]["findings"], [])
        self.assertIsNone(r["parts"][0]["first"])
