"""Independent six-history stock challenge used after the first implementation.

The input builder and the closed-form key share parameters only. All engines
finish before scoring. The test itself makes no inference from their results.
"""

from __future__ import annotations

import json
from collections import Counter
from hashlib import sha256
from itertools import product
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from types import SimpleNamespace

PARTS = ("0007", "7", "0007,\nXL")
HISTORIES = ("equal", "bin", "quantity", "early", "empty", "absent")
CLOSES = ("exact", "split", "short")
CUTOFF = "2027-03-15T10:00:00Z"
EARLIER = "2027-03-15T09:59:59Z"
FUTURE = "2027-03-15T10:00:01Z"


def packet(part, u, history, closing, reverse):
    def move(name, src, dst, qty, unit="EA", at=CUTOFF):
        return {"event": name, "lot": "L", "from": src, "to": dst, "qty": qty, "unit": unit, "at": at}

    source = [
        move("E2", None, "A", 1, "PACK"),
        move("E10", "A", "B", 2, "PACK"),
        move("F", None, "C", 99, "PACK", FUTURE),
    ]
    target = [
        move("E10", "A", "C" if history == "bin" else "B", 2 * u),
        move(
            "E2",
            None,
            "A",
            2 * u if history == "quantity" else u,
            at=EARLIER if history == "early" else CUTOFF,
        ),
        move("F", None, "C", 99 * u, at=FUTURE),
    ]
    if reverse:
        source.reverse()
        target.reverse()
    if history == "empty":
        target = []
    elif history == "absent":
        target = None

    def stock(lot, location, ea):
        return dict(lot=lot, location=location, ea=ea)

    opening = [stock("L", "A", 6 * u), stock("K", "B", 1)]
    observed = [
        stock("L", "A", 5 * u - int(closing == "short")),
        stock("L", "B", u if closing == "split" else 2 * u),
        stock("K", "B", 1),
    ]
    if closing == "split":
        observed.append(stock("L", "C", u))
    return dict(
        part=part,
        cutoff=CUTOFF,
        units={"EA": 1, "PACK": u},
        opening=opening,
        source=source,
        target=target,
        observed=observed,
    )


def _check(ok, why):
    if not ok:
        raise AssertionError(why)


def _answer(u, history, closing):
    """Derive from the supplied vectors, including the independent background lot."""
    source = (5 * u, 2 * u, 0)
    target, first = {
        "equal": (source, None),
        "bin": ((5 * u, 0, 2 * u), "E10"),
        "quantity": ((6 * u, 2 * u, 0), "E2"),
        "early": (source, "E2"),
        "empty": ((6 * u, 0, 0), "E10"),
        "absent": (None, None),
    }[history]
    observed = {"exact": source, "split": (5 * u, u, u), "short": (5 * u - 1, 2 * u, 0)}[closing]
    status = (
        "snapshot_only"
        if target is None
        else "match"
        if history == "equal" and closing == "exact"
        else "review"
    )
    return source, target, observed, first, status


def _score(parameters, result, totals):
    part, u, history, closing, reverse = parameters
    single, report = result
    a, b, c, event, status = _answer(u, history, closing)
    wanted = []
    for i, key in enumerate("ABC"):
        if a[i] != c[i] or (b is not None and a[i] != b[i]):
            wanted.append(
                dict(
                    lot="L",
                    location=key,
                    expected_ea=a[i],
                    replayed_ea=None if b is None else b[i],
                    observed_ea=c[i],
                )
            )
    decision = dict(
        status=status,
        part=part,
        expected_total_ea=1 + sum(a),
        observed_total_ea=1 + sum(c),
        first_divergence=event,
        differences=wanted,
    )
    _check(report["outcome"] == ("incomplete" if b is None else status), "batch coverage")
    _check(
        report["agreement"]
        == ("different" if wanted or event else "equal_where_observed" if b is None else "equal"),
        "comparison",
    )
    (row,) = report["parts"]
    _check(single["decision"] == decision == row["decision"], "decision")
    totals[status] += 1
    totals["supported_events"] += int(event is not None)
    totals["multiline"] += int("\n" in part)
    for view, vector in zip(("expected", "replayed", "observed"), (a, b, c), strict=True):
        expected = (
            None
            if vector is None
            else [{"lot": "K", "location": "B", "ea": 1}]
            + [{"lot": "L", "location": k, "ea": v} for k, v in zip("ABC", vector, strict=True) if v]
        )
        _check(row["closing"][view] == expected, view + " closing state")

    width = 2 if "\n" in part else 1

    def link(side, index):
        start = 2 + index * width
        span = str(start) if width == 1 else f"{start}-{start + 1}"
        return f"{side}.csv#record={index + 2}&lines={span}"

    # Physical slots are derived independently of the reader, before time filtering.
    def slot(side, name):
        idx = {"source": {"E2": 0, "E10": 1}, "target": {"E10": 0, "E2": 1}}[side][name]
        return 2 - idx if reverse else idx

    for proof, json_mode in ((row, False), (single, True)):
        if not event:
            _check(proof["first"] is None and proof["event_origins"] is None, "unsupported event")
            continue
        for side in ("source", "target"):
            missing = history == "empty" and side == "target"

            def origin(name):
                index = slot(side, name)
                return f"input.json#/{side}/{index}" if json_mode else link(side, index)

            ref = proof["event_origins"][side]
            _check(ref == (None if missing else origin(event)), "stable event identity trace")
            next_entry = proof["first"][side]
            if missing:
                _check(next_entry is None, "invented target")
            else:
                next_name = "E10" if history == "early" and side == "source" else event
                at = EARLIER if history == "early" and side == "target" else CUTOFF
                _check(
                    (next_entry["event"], next_entry["at"], next_entry["ref"])
                    == (next_name, at, origin(next_name)),
                    "chronological witness",
                )
                if not json_mode:
                    totals["event_origins"] += 1

    for actual, expected in zip(row["findings"], wanted, strict=True):
        key = expected["location"]
        _check(all(actual[k] == v for k, v in expected.items()), "amount in evidence")
        pos = {"A": 0, "B": 1, "C": 3}
        origins = {
            "opening": [link("opening", 0)] if key == "A" else [],
            "observed": [link("observed", pos[key])] if c["ABC".index(key)] else [],
        }
        for side in ("source", "target"):
            dest = "C" if side == "target" and history == "bin" else "B"
            names = ["E10", "E2"] if key == "A" else ["E10"] if key == dest else []
            indices = sorted(slot(side, k) for k in names)
            origins[side] = [link(side, index) for index in indices]
        if history in ("absent", "empty"):
            origins["target"] = None if history == "absent" else []
        _check(actual["origins"] == origins, "physical provenance")
        totals["origin_roles"] += len(origins)
        totals["contributors"] += sum(len(items or []) for items in origins.values())
    for side in ("source", "target"):
        counts = report["counts"][side]
        if side == "target" and b is None:
            _check(counts is None, "absent target counted")
        else:
            count = 0 if side == "target" and history == "empty" else 3
            _check(
                (counts["read"], counts["included"], counts["after_cutoff"])
                == (count, 2 if count else 0, 1 if count else 0),
                "cutoff",
            )


def collect(params):
    from erp_reconcile import compare_exports, explain

    from .conformance import write_group

    results = []
    with TemporaryDirectory(prefix="joint stock exercise ") as temp:
        for i, p in enumerate(params):
            data = packet(*p)
            folder = Path(temp) / str(i)
            folder.mkdir()
            write_group(folder, [SimpleNamespace(packet=data)])
            ref = compare_exports(folder)
            indexed = compare_exports(folder, engine="sqlite")
            _check(ref == indexed, "Replay engines disagree")
            results.append((explain(data), indexed))
    return results


def evaluate(parameters=None, seed=3201):
    params = (
        list(product(PARTS, (1, 3, 12), HISTORIES, CLOSES, (False, True)))
        if parameters is None
        else list(parameters)
    )
    Random(seed).shuffle(params)
    results = collect(params)
    digest = sha256(json.dumps(results, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    totals = Counter(cases=len(results), false_passes=0, unsupported_events=0, wrong_attribution=0)
    for key, result in zip(params, results, strict=True):
        try:
            _score(key, result, totals)
        except (AssertionError, KeyError, ValueError) as e:
            raise AssertionError(f"Incorrect held-out result {key!r}: {e}") from e
    return dict(totals, seed=seed, predictions_sha256=digest)


if __name__ == "__main__":
    print(json.dumps(evaluate(), sort_keys=True))
