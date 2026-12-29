"""Public decisions from independent, hand-derived stock histories."""

import unittest


class InventoryTests(unittest.TestCase):
    def test_missing_history_does_not_manufacture_a_cause(self):
        from erp_reconcile import reconcile

        packet = {
            "part": "0007",
            "cutoff": "2027-01-14T10:00:00Z",
            "units": {"EA": 1},
            "opening": [{"lot": "L", "location": "A", "ea": 6}],
            "source": [
                {
                    "event": "M",
                    "at": "2027-01-14T10:00:00Z",
                    "lot": "L",
                    "from": "A",
                    "to": "B",
                    "qty": 6,
                    "unit": "EA",
                }
            ],
            "target": None,
            "observed": [{"lot": "L", "location": "C", "ea": 6}],
        }
        self.assertEqual(
            reconcile(packet).to_dict(),
            {
                "part": "0007",
                "status": "snapshot_only",
                "expected_total_ea": 6,
                "observed_total_ea": 6,
                "first_divergence": None,
                "differences": [
                    {
                        "lot": "L",
                        "location": "B",
                        "expected_ea": 6,
                        "replayed_ea": None,
                        "observed_ea": 0,
                    },
                    {
                        "lot": "L",
                        "location": "C",
                        "expected_ea": 0,
                        "replayed_ea": None,
                        "observed_ea": 6,
                    },
                ],
            },
        )
