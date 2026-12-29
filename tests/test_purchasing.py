from tests.test_exports import read, write
from tests.test_operations import LATER, STAMP, OperationsCase


def receipt(
    event, qty, location="A", condition="accepted", reply="received", unit="EA", revision="terms-17"
):
    return dict(
        event=event,
        at=STAMP,
        lot="L1",
        location=location,
        qty=qty,
        unit=unit,
        unit_revision=revision,
        condition=condition,
        request="K-" + event,
        reply=reply,
    )


def purchase(receipts, expected, ordered="100", changes=None):
    return dict(
        id="PO/01",
        part="0007",
        ordered_ea=ordered,
        returns_reopen=True,
        receipts=receipts,
        changes=changes or [],
        observed=expected,
    )


def totals(received, accepted, quarantine=0, rejected=0, returned=0, outstanding=0):
    return {k: str(v) for k, v in locals().items()}


class PurchaseTests(OperationsCase):
    def test_eighty_arrive_only_seventy_five_usable(self):
        self.journals({}, [("P1", "", "A", 75, STAMP), ("P2", "", "B", 5, STAMP)], {"A": 75, "B": 5})
        line = purchase(
            [receipt("P1", "75"), receipt("P2", "5", "B", "quarantine")], totals(80, 80, outstanding=20)
        )
        self.orders(purchases=[line])
        r = self.check("review")
        self.assertEqual(r["parts"][0]["decision"]["status"], "match")
        (order,) = r["operations"]["records"]
        self.assertEqual(
            order["expected"],
            dict(received=80, accepted=75, quarantine=5, rejected=0, returned=0, outstanding=20),
        )
        self.assertEqual([f["code"] for f in r["operations"]["findings"]], ["accepted", "quarantine"])
        self.assertIn(
            "operations.json#/purchases/0/observed/accepted", r["operations"]["findings"][0]["origins"]
        )
        line["observed"] = totals(80, 75, 5, outstanding=20)
        self.orders(purchases=[line])
        self.check("match")

    def test_later_return_does_not_hide_an_over_receipt(self):
        # Eight arrive on a seven-piece order, then one goes back.
        # A return may reopen capacity for a later receipt, never an earlier one.
        when = "2027-01-14T09:15:00Z"
        change = dict(
            event="X",
            receipt="P1",
            at=when,
            action="return",
            qty="1",
            unit="EA",
            **{"from": "A", "to": None},
        )
        for at, outcome in [(STAMP, "review"), (LATER, "match")]:
            with self.subTest(second=at):
                self.journals(
                    {},
                    [("P1", "", "A", 7, STAMP), ("P2", "", "A", 1, at), ("X", "A", "", 1, when)],
                    {"A": 7},
                )
                line = purchase(
                    [dict(receipt("P2", "1"), at=at), receipt("P1", "7")],
                    totals(8, 7, returned=1),
                    "7",
                    [change],
                )
                self.orders(purchases=[line])
                r = self.check(outcome)
                if outcome == "review":
                    (finding,) = r["operations"]["findings"]
                    self.assertEqual((finding["code"], finding["event"]), ("over_receipt", "P2"))

    def test_quarantine_release_reject_and_return(self):
        self.journals(
            {},
            [
                ("P1", "", "B", 12, STAMP),
                ("Q1", "B", "A", 6, LATER),
                ("Q2", "B", "C", 4, LATER),
                ("Q3", "C", "", 3, LATER),
            ],
            {"A": 6, "B": 2, "C": 1},
        )
        changes = [
            {
                "event": event,
                "receipt": "P1",
                "action": op,
                "at": LATER,
                "from": src,
                "to": dest,
                "qty": qty,
                "unit": "EA",
            }
            for event, op, src, dest, qty in [
                ("Q1", "release", "B", "A", "6"),
                ("Q2", "reject", "B", "C", "4"),
                ("Q3", "return", "C", None, "3"),
            ]
        ]
        line = purchase(
            [receipt("P1", "1", "B", "quarantine", unit="BOX")],
            totals(12, 6, 2, 1, 3, 3),
            "12",
            list(reversed(changes)),
        )
        self.orders(purchases=[line])
        order = self.check("match")["operations"]["records"][0]
        self.assertEqual(order["undelivered"], 0)
        self.assertEqual(order["expected"]["outstanding"], 3)
        self.assertEqual([row["event"] for row in order["receipts"][0]["changes"]], ["Q1", "Q2", "Q3"])
        line["returns_reopen"] = False
        self.orders(purchases=[line])
        self.assertEqual(self.check("review")["operations"]["findings"][0]["code"], "outstanding")

    def test_return_uses_original_approved_factor(self):
        authority = read(self.data, "authority.json")
        authority["revisions"] = {"T0": {"0007": {"BOX": 6}}}
        write(self.data, authority, "authority.json")
        self.journals({}, [("P1", "", "A", 12, STAMP), ("X", "A", "", 6, LATER)], {"A": 6})
        change = {
            "event": "X",
            "receipt": "P1",
            "action": "return",
            "at": LATER,
            "from": "A",
            "to": None,
            "qty": "1",
            "unit": "BOX",
        }
        line = purchase(
            [receipt("P1", "2", unit="BOX", revision="T0")],
            totals(12, 6, returned=6, outstanding=6),
            "12",
            [change],
        )
        self.orders(purchases=[line])
        record = self.check("match")["operations"]["records"][0]["receipts"][0]
        self.assertEqual(record["changes"][0]["ea"], 6)
        self.assertEqual(record["changes"][0]["unit_revision"], "T0")
        change["receipt"] = "MISSING"
        self.orders(purchases=[line])
        self.check("invalid")


class LostReplyTests(OperationsCase):
    def setUp(self):
        super().setUp()
        self.journals({}, [("G1", "", "A", 6, STAMP)], {"A": 6})
        self.line = purchase([receipt("G1", "6", reply="lost")], totals(6, 6), "6")
        self.proof = dict(
            request="K-G1", event="G1", commits=1, revision="R1", before_restart="6", after_restart="6"
        )
        self.orders(purchases=[self.line], recoveries=[self.proof])

    def test_read_after_restart_and_missing_history(self):
        r = self.check("match")
        received = r["operations"]["records"][0]["receipts"][0]
        self.assertEqual(received["resolution"], "observed_once")
        self.assertEqual(received["ea"], 6)
        self.assertEqual(r["parts"][0]["decision"]["observed_total_ea"], 6)
        (self.data / "target.csv").unlink()
        r = self.check("incomplete")
        self.assertEqual(r["operations"]["records"][0]["receipts"][0]["resolution"], "uncertain")
        self.assertIsNone(r["parts"][0]["first"])
        self.assertEqual(r["parts"][0]["decision"]["status"], "snapshot_only")

    def test_missing_proof_cannot_authorize_a_retry(self):
        self.orders(purchases=[self.line])
        r = self.check("incomplete")
        self.assertEqual(r["operations"]["records"][0]["receipts"][0]["resolution"], "uncertain")
        self.assertIn("K-G1", str(r["issues"]))

    def test_incomplete_order_feed_cannot_confirm_unique_effect(self):
        self.orders(purchases=[self.line], recoveries=[self.proof], complete=False)
        r = self.check("incomplete")
        self.assertEqual(r["operations"]["records"][0]["receipts"][0]["resolution"], "uncertain")

    def test_duplicate_effect_and_wrong_display_are_independent(self):
        self.proof.update(commits=2, after_restart="12")
        self.orders(purchases=[self.line], recoveries=[self.proof])
        r = self.check("review")
        self.assertEqual(
            [f["code"] for f in r["operations"]["findings"]], ["commit_count", "after_restart"]
        )
        self.assertIsNone(r["parts"][0]["first"])
        self.assertEqual(r["operations"]["records"][0]["receipts"][0]["resolution"], "conflict")

    def test_readbacks_for_another_receipt_cannot_show_this_receipt_was_short(self):
        self.proof.update(event="P2", before_restart="5", after_restart="5")
        self.orders(purchases=[self.line], recoveries=[self.proof])
        r = self.check("review")
        self.assertEqual([item["code"] for item in r["operations"]["findings"]], ["receipt_identity"])
        self.assertEqual(r["operations"]["records"][0]["receipts"][0]["resolution"], "conflict")

    def test_two_attempts_cannot_be_claimed_as_two_receipts(self):
        duplicate = dict(self.line["receipts"][0], event="G2")
        self.line["receipts"].append(duplicate)
        self.orders(purchases=[self.line], recoveries=[self.proof])
        r = self.check("invalid")
        self.assertIn("request", str(r["issues"]))
