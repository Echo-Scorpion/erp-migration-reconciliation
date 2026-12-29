"""Streaming scale inputs and closed-form expectations. No library imports."""

from __future__ import annotations

import json
from datetime import datetime, timedelta


def _json(root, name, value):
    (root / name).write_text(
        json.dumps(value, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline=""
    )


def _identity(i, parts, lots):
    pair = i // 2
    return f"{pair % parts:05}", f"L{pair // parts % lots:03}"


def generate(root, n, parts, lots):
    """Every pair returns six pieces to A. Two different target pairs go wrong."""
    if n % 2 or parts < 2 or lots < 1 or n < 2 * parts * lots:
        raise ValueError("Use an even row count covering all part/lot pairs and at least two parts")
    root.mkdir()
    labels = [f"{i:05}" for i in range(parts)]
    batches = [f"L{i:03}" for i in range(lots)]
    units = {"EA": 1, "BOX": 12}
    catalog = {
        key: dict(scale=0, units=units, lots=batches, locations=["A", "B", "C", "TRANSIT"])
        for key in labels
    }
    bad = _identity(n - 3, parts, lots)
    with (
        (root / "opening.csv").open("w", encoding="utf-8", newline="") as opening,
        (root / "observed.csv").open("w", encoding="utf-8", newline="") as observed,
    ):
        for file in (opening, observed):
            file.write("part,lot,location,ea\n")
        for key in labels:
            for lot in batches:
                opening.write(f"{key},{lot},A,24\n")
                if (key, lot) == bad:
                    observed.write(f"{key},{lot},A,18\n{key},{lot},TRANSIT,6\n")
                else:
                    observed.write(f"{key},{lot},A,24\n")
    base = datetime(2027, 1, 1)
    with (
        (root / "source.csv").open("w", encoding="utf-8", newline="") as source,
        (root / "target.csv").open("w", encoding="utf-8", newline="") as target,
    ):
        source.write("event,part,lot,from,to,qty,unit,at\n")
        target.write("sku,document,posted_utc,batch,from_bin,to_bin,quantity,uom\n")
        for i in range(n):
            if i % 64 == 0:
                at = (base + timedelta(seconds=i // 64)).isoformat() + "Z"
            part, lot = _identity(i, parts, lots)
            event = f"E{i:010}"
            route = "B,A" if i % 2 else "A,B"
            source.write(f"{event},{part},{lot},{route},0.5,BOX,{at}\n")
            if i == n - 3:
                route = "B,TRANSIT"
            elif i == n - 2:
                route = "A,C"
            elif i == n - 1:
                route = "C,A"
            target.write(f"{part},{event},{at},{lot},{route},006,EA\n")
    files = {
        role: {"rows": count, "complete": True, "export_id": role + "-exercise"}
        for role, count in (
            ("source", n),
            ("target", n),
            ("opening", parts * lots),
            ("observed", parts * lots + 1),
        )
    }
    _json(
        root,
        "manifest.json",
        dict(
            format="stock-exports/1",
            scope="Generated stock",
            cutoff=at,
            mapping_revision="M1",
            parts=catalog,
            files=files,
        ),
    )
    _json(
        root,
        "authority.json",
        dict(
            revision="v1",
            units={k: units for k in labels},
            expected_close={
                k: [{"lot": lot, "location": "A", "ea": "24"} for lot in batches] for k in labels
            },
        ),
    )


def require(test, why):
    if not test:
        raise AssertionError(why)


def validate(report, n, parts, lots):
    """Compute expected balances from paired conservation, independently of replay."""
    require(
        report["outcome"] == "review" and report["coverage"] == "complete", "Invalid overall decision"
    )
    for role in ("source", "target"):
        c = report["counts"][role]
        require(c["included"] == n and c["read"] == n and c["rejected"] == 0, "Wrong ledger size")
        require(c["transformed"] == (n if role == "source" else 0), "Conversion count")
    require(len(report["parts"]) == parts, "Lost partitions")
    count = 0
    part_index = (n // 2 - 2) % parts
    lot_index = ((n // 2 - 2) // parts) % lots
    for i, row in enumerate(report["parts"]):
        decision = row["decision"]
        require(decision["part"] == f"{i:05}", "Part ID lost or reordered")
        require(
            decision["expected_total_ea"] == decision["observed_total_ea"] == 24 * lots, "Grand totals"
        )
        require(row["control_differences"] == [], "Original control totals changed")
        require(row["coverage"] == "complete", "Part coverage")
        first = n - 3 if i == part_index else n - 2 if i == (part_index + 1) % parts else None
        require(
            decision["status"] == ("review" if first is not None else "match"), "Wrong part decision"
        )
        if first is not None:
            count += 1
            require(decision["first_divergence"] == f"E{first:010}", "Missed earliest fault")
            for side in ("source", "target"):
                require(
                    row["first"][side]["ref"] == f"{side}.csv#record={first + 2}&lines={first + 2}",
                    "Wrong event origin",
                )
        else:
            require(row["first"] is None, "Invented first event")
        expected = {(f"L{j:03}", "A"): 24 for j in range(lots)}
        actual = expected.copy()
        if i == part_index:
            lot = f"L{lot_index:03}"
            actual[lot, "A"] = 18
            actual[lot, "TRANSIT"] = 6
            require(
                [
                    (d["lot"], d["location"], d["expected_ea"], d["replayed_ea"], d["observed_ea"])
                    for d in row["findings"]
                ]
                == [(lot, "A", 24, 18, 18), (lot, "TRANSIT", 0, 6, 6)],
                "Wrong discrepancies",
            )
            times = 1 + (n // 2 - 2) // (parts * lots)
            expected_refs = times * 2
            origin = row["findings"][0]
            require(
                origin["movement_counts"] == {"source": expected_refs, "target": expected_refs - 1},
                "Missing contributors",
            )
            require(origin["trace_required"] == (expected_refs > 128), "Incorrect long-trace flag")
        else:
            require(row["findings"] == [], "Unexpected closing difference")
        for view, answer in (("expected", expected), ("replayed", actual), ("observed", actual)):
            balances = row["closing"][view]
            require(
                len(balances) == len(answer)
                and {(b["lot"], b["location"]): b["ea"] for b in balances} == answer,
                f"Wrong {view} close",
            )
    require(count == 2, "Expected exactly two historical differences")
    return count
