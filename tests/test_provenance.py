import csv

from erp_reconcile import capture, trace, verify_bundle
from tests.test_exports import BatchCase, edit, read, write


class ProvenanceTests(BatchCase):
    def test_malformed_csv_reports_the_logical_record_and_exact_physical_span(self):
        source = self.data / "source.csv"
        valid = source.read_bytes()
        broken = b'M3,0007,L1,A,B,6,EA,2027-01-14T09:35:00Z,"line 1\nunfinished'
        for tail in (broken, broken + b'\xff"\n'):
            source.write_bytes(valid + tail)
            result = self.compare()
            self.assertEqual(result["outcome"], "invalid")
            self.assertIn("source.csv#record=3&lines=4-5", result["issues"][-1])
            counts = result["counts"]["source"]
            self.assertEqual((counts["read"], counts["included"], counts["rejected"]), (2, 1, 1))
            self.assertEqual(result, self.compare(engine="sqlite"))
        source.write_bytes(b"malformed,\xffheader")
        bad_header = self.compare()
        self.assertEqual(bad_header["counts"]["source"]["read"], 0)
        self.assertIn("header", bad_header["issues"][-1])

    def test_frozen_conversion_revision_survives_a_new_pack_size(self):
        authority = read(self.data, "authority.json")
        authority["revisions"] = {"terms-16": {"0007": {"BOX": 6, "EA": 1}}}
        write(self.data, authority, "authority.json")
        edit(self.data, "source.csv", "unit,at", "unit,unit_revision,at")
        edit(self.data, "source.csv", "6,EA,", "1,BOX,terms-16,")
        edit(self.data, "target.csv", "A,C", "A,B")
        edit(self.data, "observed.csv", ",C,6", ",B,6")
        report = self.compare()
        self.assertEqual(report["outcome"], "match", report["issues"])
        self.assertEqual(report, self.compare(engine="sqlite"))
        row = next(trace(self.data, "0007", "L1", "B"))
        self.assertEqual((row["factor"], row["unit_revision"]), ("6", "terms-16"))
        edit(self.data, "source.csv", "terms-16", "unapproved")
        invalid = self.compare()
        self.assertEqual(invalid["outcome"], "invalid")
        self.assertIn("unapproved", str(invalid["issues"]))

    def test_original_values_including_padded_ids_and_conversion(self):
        m = read(self.data)
        m["files"]["source"]["export_id"] = "X-06"
        m["files"]["source"]["maps"] = {"unit": {"CARTON": "BOX"}}
        write(self.data, m)
        edit(self.data, "source.csv", ",6,EA", ",0.5,CARTON")
        for engine in ("reference", "sqlite"):
            res = self.compare(engine=engine, chunk_size=1)
            self.assertEqual(res["outcome"], "review", res["issues"])
            c = res["counts"]["source"]
            self.assertEqual((c["transformed"], c["rejected"], c["export_id"]), (1, 0, "X-06"))
        (row,) = trace(self.data, "0007", "L1", "B")
        self.assertEqual(row["signed_ea"], 6)
        self.assertEqual(row["original"]["qty"], "0.5")
        self.assertEqual(row["original"]["unit"], "CARTON")
        self.assertIn("\n", row["original"]["note"])
        self.assertEqual(row["factor"], "12")
        self.assertEqual(row["authority"], "terms-17")
        self.assertEqual(row["export_id"], "X-06")
        self.assertEqual(row["mapping_revision"], "2027-Q1")
        other = next(trace(self.data, "0007", "L1", "C"))
        self.assertEqual(other["original"]["quantity"], "006")
        self.assertEqual(other["original"]["sku"], "0007")

    def test_rejection_freezes_an_auditable_prefix(self):
        m = read(self.data)
        m["files"]["source"]["rows"] = 4
        write(self.data, m)
        with (self.data / "source.csv").open("a", encoding="utf-8") as f:
            f.write(
                "M3,0007,L1,B,A,6,EA,2027-01-14T10:00:01Z,late\n"
                "M4,0007,L1,B,A,6,BAD,2027-01-14T09:20:00Z,bad unit\n"
                "M5,0007,L1,B,C,6,EA,2027-01-14T09:20:00Z,unread\n"
            )
        for engine in ("reference", "sqlite"):
            res = self.compare(engine=engine)
            self.assertEqual(res["outcome"], "invalid")
            self.assertIn("record=4&lines=5", res["issues"][-1])
            counts = res["counts"]["source"]
            self.assertEqual(
                [counts[k] for k in ["read", "included", "rejected", "after_cutoff"]], [3, 1, 1, 1]
            )
            self.assertTrue(counts["stopped"])
            self.assertEqual(res["parts"], [])
        run = self.root / "invalid"
        self.assertEqual(capture(self.data, run), verify_bundle(run))

    def test_duplicates_are_also_reproducible_between_engines(self):
        with (self.data / "target.csv").open("a", encoding="utf-8") as f:
            f.write("0007,M2,2027-01-14T10:00:00Z,L1,A,B,6,EA\n")
        a = self.compare()
        self.assertEqual(a, self.compare(engine="sqlite", chunk_size=1))
        self.assertEqual(a["counts"]["target"]["rejected"], 1)

    def test_all_257_contributors_preserved_beyond_inline_limit(self):
        m = read(self.data)
        m["files"]["source"]["rows"] = 257
        write(self.data, m)
        with (self.data / "source.csv").open("a", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            for i in range(256):
                writer.writerow(
                    [f"X{i:03}", "0007", "L1", "B", "A", 1, "EA", "2027-01-14T09:55:00Z", ""]
                )
        r = self.compare(engine="sqlite")
        finding = next(x for x in r["parts"][0]["findings"] if x["location"] == "B")
        self.assertTrue(finding["trace_required"])
        self.assertEqual(len(finding["origins"]["source"]), 128)
        self.assertEqual(finding["movement_counts"]["source"], 257)
        rows = list(trace(self.data, "0007", "L1", "B"))
        self.assertEqual(rows[-1]["ref"], "source.csv#record=258&lines=259")
        self.assertEqual(len(rows), 257)
        self.assertEqual(sum(x["signed_ea"] for x in rows), 6 - 256)
