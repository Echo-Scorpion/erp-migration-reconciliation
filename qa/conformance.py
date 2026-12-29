"""Cross-check blinded stock cases through both export engines and row evidence."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from erp_reconcile import compare_exports, explain

from .cases import cases

J = ("event", "part", "lot", "from", "to", "qty", "unit", "at")
T = ("sku", "document", "posted_utc", "batch", "from_bin", "to_bin", "quantity", "uom")
B = ("part", "lot", "location", "ea")


def _assert(ok, message):
    if not ok:
        raise AssertionError(message)


def write_group(folder, group):
    """Only packets go into the runtime folder. Keep the answer key separate."""
    stock = {}
    manifests = {}
    by_key = {}
    unseen = group[0].packet["target"] is None
    for case in group:
        d = case.packet
        part = d["part"]
        manifest = {"scale": 0, "units": d["units"], "locations": set(), "lots": set()}
        for role in ("opening", "source", "target", "observed"):
            for row in d[role] or []:
                manifest["lots"].add(row["lot"])
                for col in ("from", "to", "location"):
                    if row.get(col):
                        manifest["locations"].add(row[col])
        for k in ("lots", "locations"):
            manifest[k] = sorted(manifest[k])
        stock[part] = manifest
    for role, header in (("opening", B), ("source", J), ("target", T), ("observed", B)):
        if role == "target" and unseen:
            manifests[role] = None
            continue
        n = 0
        with (folder / (role + ".csv")).open("w", encoding="utf-8", newline="") as out:
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(header)
            for case in group:
                packet = case.packet
                part = packet["part"]
                for row in packet[role]:
                    n += 1
                    ref = f"{role}.csv#record={n + 1}&lines={n + 1}"
                    if header == B:
                        writer.writerow((part, row["lot"], row["location"], row["ea"]))
                    elif header == T:
                        writer.writerow(
                            (
                                part,
                                row["event"],
                                row["at"],
                                row["lot"],
                                row["from"],
                                row["to"],
                                row["qty"],
                                row["unit"],
                            )
                        )
                    else:
                        writer.writerow([part if c == "part" else row[c] for c in J])
                    if row.get("at", "") <= packet["cutoff"]:
                        for loc in set(row.get(k) for k in ("location", "from", "to")) - {None}:
                            by_key.setdefault((part, role, row["lot"], loc), []).append(ref)
                        if "event" in row:
                            by_key[part, role, row["event"]] = ref
        manifests[role] = dict(rows=n, complete=True)
    spec = dict(
        format="stock-exports/1",
        scope="exercise",
        cutoff=group[0].packet["cutoff"],
        mapping_revision="v1",
        parts=stock,
        files=manifests,
    )
    (folder / "manifest.json").write_text(json.dumps(spec), encoding="utf-8")
    authority = {c.packet["part"]: c.packet["units"] for c in group}
    (folder / "authority.json").write_text(
        json.dumps(dict(revision="A1", units=authority)), encoding="utf-8"
    )
    return by_key


def event_pair(case, refs=None):
    """Locate both witnesses from the answer key, without replaying either ledger."""
    p = case.packet
    event = case.expected["first_divergence"]
    if event is None:
        return None
    boundary = min(
        (row["at"], event) for side in ("source", "target") for row in p[side] if row["event"] == event
    )
    pair = {}
    for side in ("source", "target"):
        available = [
            (row["at"], row["event"], i, row)
            for i, row in enumerate(p[side])
            if boundary <= (row["at"], row["event"]) and row["at"] <= p["cutoff"]
        ]
        if not available:
            pair[side] = None
            continue
        at, name, index, row = min(available)
        ref = refs[p["part"], side, name] if refs is not None else f"input.json#/{side}/{index}"
        pair[side] = dict(
            at=at,
            event=name,
            lot=row["lot"],
            src=row["from"],
            dst=row["to"],
            ea=row["qty"] * p["units"][row["unit"]],
            ref=ref,
        )
    return pair


def audit(group, root):
    refs = write_group(root, group)
    ref = compare_exports(root)
    sql = compare_exports(root, engine="sqlite")
    _assert(ref == sql, "Independent SQL and in-memory findings differ")
    _assert(len(ref["parts"]) == len(group), ref["issues"])
    records = {row["decision"]["part"]: row for row in ref["parts"]}
    checked = Counter()
    for c in group:
        part = c.packet["part"]
        result = records[part]
        wanted = c.expected
        actual = result["decision"]
        checked[wanted["status"]] += 1
        checked["first_events"] += int(wanted["first_divergence"] is not None)
        checked["false_passes"] += int(actual["status"] == "match" and wanted["status"] != "match")
        checked["false_warnings"] += int(actual["status"] != "match" and wanted["status"] == "match")
        _assert(actual == wanted, f"{part} expected {wanted}, got {actual}")
        single = explain(c.packet)
        _assert(single["decision"] == wanted, part + " JSON decision differs")
        _assert(single["first"] == event_pair(c), part + " JSON event evidence differs")
        _assert(result["first"] == event_pair(c, refs), part + " CSV event evidence differs")
        checked["unsupported_events"] += int(
            wanted["first_divergence"] is None and result["first"] is not None
        )
        for view, close in (("expected", c.source_close), ("replayed", c.target_close)):
            rows = result["closing"][view]
            if close is None:
                _assert(rows is None, part + " inferred absent history")
            else:
                _assert(
                    {(b["lot"], b["location"]): b["ea"] for b in rows}
                    == {k: v for k, v in close.items() if v},
                    part + " wrong close",
                )
        for finding, expected in zip(result["findings"], wanted["differences"], strict=True):
            _assert({key: finding[key] for key in expected} == expected, part + " wrong finding")
            _assert(
                set(finding["origins"]) == {"opening", "source", "target", "observed"},
                part + " missing role",
            )
            for role, origins in finding["origins"].items():
                want = refs.get((part, role, finding["lot"], finding["location"]), [])
                if role == "target" and c.packet["target"] is None:
                    want = None
                _assert(origins == want, f"{part} incorrect {role} origins")
                if role in ("source", "target"):
                    count = None if want is None else len(want)
                    _assert(finding["movement_counts"][role] == count, part + " movement count")
                checked["roles_checked"] += 1
                checked["references_checked"] += len(origins or [])
        if result["first"]:
            checked["event_refs_checked"] += sum(row is not None for row in result["first"].values())
    return checked


def owner_variations(variants=40, seed=1711):
    """Score externally supplied v1 answers without passing labels into the reader."""
    from random import Random

    from .cases import transform

    root = Path(__file__).resolve().parents[1]
    rng = Random(seed)
    supplied = []
    for folder in sorted((root / "examples").iterdir()):
        before = json.loads((folder / "input.json").read_bytes())
        answer = json.loads((root / "expected" / (folder.name + ".json")).read_bytes())
        supplied.append((before, answer))
    ordered = supplied * variants
    rng.shuffle(ordered)
    packets = []
    keys = []
    for serial, (before, answer) in enumerate(ordered):
        p, key = transform(before, answer, rng, serial)
        packets.append(p)
        keys.append(key)
    computed = [explain(p) for p in packets]
    counts = Counter(cases=len(keys), first_events=0, false_passes=0, unsupported_events=0)
    for i, (report, key) in enumerate(zip(computed, keys, strict=True)):
        actual = report["decision"]
        counts[key["status"]] += 1
        counts["first_events"] += key.get("first_divergence") is not None
        counts["false_passes"] += key["status"] != "match" and actual["status"] == "match"
        counts["unsupported_events"] += (
            key.get("first_divergence") is None and actual.get("first_divergence") is not None
        )
        _assert(actual == key, f"Transformed packet {i} differs from the original independent answer")
        if key["status"] == "invalid":
            ref = report["error_origin"].split("/")[-1]
            _assert(
                packets[i][key["side"]][int(ref)]["event"] == key["event"],
                "Wrong conversion error origin",
            )
    return dict(counts)


def evaluate(variants=16, seed=456):
    batch = list(cases(variants, seed))
    counts = Counter()
    for incomplete in (True, False):
        group = [c for c in batch if (c.packet["target"] is None) == incomplete]
        with TemporaryDirectory(prefix="blind audit ") as root:
            counts += audit(group, Path(root))
    return dict(
        counts,
        cases=len(batch),
        variants=variants,
        seed=seed,
        false_passes=counts["false_passes"],
        false_warnings=counts["false_warnings"],
        unsupported_events=counts["unsupported_events"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--variants", type=int, default=16)
    parser.add_argument("--seed", type=int, default=456)
    parser.add_argument(
        "--owner-answers", action="store_true", help="Transform the original independent packet answers"
    )
    args = parser.parse_args()
    if args.variants < 1:
        parser.error("Choose one or more variants")
    scorer = owner_variations if args.owner_answers else evaluate
    print(json.dumps(scorer(args.variants, args.seed), sort_keys=True))
