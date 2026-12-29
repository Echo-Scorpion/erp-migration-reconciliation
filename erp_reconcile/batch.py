"""Batch policy, coverage and evidence, independent of the storage engine."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import asdict
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from .evidence import describe
from .exports import LEDGERS, MAX_TICKS, ROLES, Part, Profile, ReadStats, facts, fingerprint, profile
from .indexed import CheckpointError, Index
from .inventory import Movement, compare_closes
from .operations import order_controls, reconcile_orders
from .reference import Memory
from .validation import InputError, canonical, decode


def _origins(store, part, keys, history):
    refs = {
        k: {"opening": [], "source": [], "target": [] if history else None, "observed": []}
        for k in keys
    }
    sizes = {k: {side: 0 for side in LEDGERS} for k in keys}
    if not keys:
        return refs, sizes
    for role in ("opening", "observed"):
        for key, row in store.balances(part, role).items():
            if key in keys:
                refs[key][role].append(row.ref)
    for role in LEDGERS:
        if not history and role == "target":
            continue
        for event in store.movements(part, role):
            for loc in {event.src, event.dst}:
                key = event.lot, loc
                if key in keys:
                    sizes[key][role] += 1
                    if len(refs[key][role]) < 128:
                        refs[key][role].append(event.ref)
    return refs, sizes


def trace(folder: Path | str, part: str, lot: str, location: str):
    """Stream every original contribution, including those beyond the inline limit."""
    folder = Path(folder)
    source = fingerprint(folder)
    p = profile(folder)
    if part not in p.parts or lot not in p.parts[part].lots or location not in p.parts[part].locations:
        raise InputError("Trace key is outside declared scope")
    for role in ROLES:
        meta = p.files[role]
        if not meta or role + ".csv" not in source:
            continue
        raw = {}
        for _, which, row in facts(folder, p, role, original=raw):
            if which != part or row is None or row.lot != lot:
                continue
            if isinstance(row, Movement):
                if location not in (row.src, row.dst):
                    continue
                delta = row.ea * (int(location == row.dst) - int(location == row.src))
            elif location == row.location:
                delta = row.ea
            else:
                continue
            yield {
                "side": role,
                "part": part,
                "signed_ea": delta,
                "scale": p.parts[part].scale,
                "mapping_revision": p.mapping_revision,
                "authority": p.authority,
                "unit_revision": raw.get("unit_revision", p.authority) if role in LEDGERS else None,
                "factor": raw.pop("_factor"),
                "original": raw.copy(),
                "export_id": meta.get("export_id"),
                "declared_complete": meta["complete"],
                **asdict(row),
            }
    if source != fingerprint(folder):
        raise InputError("Source changed while tracing. Discard this trace")


def _close_rows(balances):
    if balances is None:
        return None
    return [
        {"lot": lot, "location": loc, "ea": qty} for (lot, loc), qty in sorted(balances.items()) if qty
    ]


def _control_digest(rows, rule: Part):
    """Compare physical control quantities across retests, independent of order and scale."""
    values = {}
    for row in rows:
        key = row["lot"], row["location"]
        if key in values:
            raise InputError(f"Duplicate independent balance for {key!r}")
        values[key] = Fraction(rule.ticks(row["ea"]), 10**rule.scale)
    return sha256(
        canonical(sorted((lot, loc, str(value)) for (lot, loc), value in values.items() if value))
    ).hexdigest()


def _control(rows, part, rule: Part, expected):
    control = {}
    refs = {}
    root = "authority.json#/expected_close/" + part.replace("~", "~0").replace("/", "~1")
    for i, row in enumerate(rows):
        key = row["lot"], row["location"]
        if key in control:
            raise InputError(f"Duplicate independent balance at {root}/{i}")
        control[key] = rule.ticks(row["ea"])
        refs[key] = f"{root}/{i}"
    return [
        {
            "lot": k[0],
            "location": k[1],
            "authority_ea": control.get(k, 0),
            "expected_ea": expected.get(k, 0),
            "origin": refs.get(k, root),
            "basis": "exported" if k in control else "implicit_zero",
        }
        for k in sorted(control.keys() | expected.keys())
        if control.get(k, 0) != expected.get(k, 0)
    ]


def _event_origins(store, part, first):
    """A changed timestamp can shift an event past a different competing row."""
    if first is None:
        return None
    return {
        role: record.ref if (record := store.event(part, role, first.event)) else None
        for role in LEDGERS
    }


def _part_report(store, p: Profile, part: str, history: bool, anchor):
    state = store.calculate(part, history, anchor)
    for balances in (state.expected, state.observed, state.replayed):
        if balances and any(abs(n) > MAX_TICKS for n in balances.values()):
            raise InputError(f"{part} exceeds the exact storage range")
    result = compare_closes(part, state.expected, state.replayed, state.observed, state.first)
    controls = (
        _control(p.checks[part], part, p.parts[part], state.expected) if part in p.checks else None
    )
    keys = {(d.lot, d.location) for d in result.differences}
    keys.update((d["lot"], d["location"]) for d in controls or [])
    refs, sizes = _origins(store, part, keys, history)
    report = describe(result, refs.__getitem__)
    report["event_origins"] = _event_origins(store, part, state.first)
    for finding in [*report["findings"], *(controls or [])]:
        key = finding["lot"], finding["location"]
        finding["origins"] = refs[key]
        finding["movement_counts"] = sizes[key]
        if not history:
            finding["movement_counts"]["target"] = None
        finding["trace_required"] = any((n or 0) > 128 for n in sizes[key].values())
    report["scale"] = p.parts[part].scale
    report["closing"] = {
        "expected": _close_rows(state.expected),
        "replayed": _close_rows(state.replayed),
        "observed": _close_rows(state.observed),
    }
    report["control_differences"] = controls
    if report["control_differences"]:
        report["agreement"] = "different"
    return report


def _available(store, p, part, complete):
    """Compare only supported pairs when the ordinary stock decision is impossible."""
    history = {"source", "target"} <= complete
    both = store.first_difference(part) if history else None
    balances = {}
    if "opening" in complete:
        for role, name in (("source", "expected"), ("target", "replayed")):
            if role in complete:
                balances[name] = store.ledger(part, role)
    if "observed" in complete:
        balances["observed"] = {k: v.ea for k, v in store.balances(part, "observed").items()}
    control_view = next(iter(balances), None) if part in p.checks else None
    controls = (
        _control(p.checks[part], part, p.parts[part], balances[control_view]) if control_view else None
    )
    if len(balances) < 2 and not control_view:
        if not history:
            return None
        balances = {}
    if any(abs(value) > MAX_TICKS for view in balances.values() for value in view.values()):
        raise InputError(f"{part} exceeds the exact storage range")
    keys = {key for b in balances.values() for key in b}
    different = {k for k in keys if len({b.get(k, 0) for b in balances.values()}) > 1}
    have_control = {(r["lot"], r["location"]) for r in controls or []}
    refs, sizes = _origins(store, part, different | have_control, "target" in complete)
    rows = []
    for key in different | have_control:
        for role in set(ROLES) - complete:
            refs[key][role] = None
            if role in LEDGERS:
                sizes[key][role] = None
    for row in controls or []:
        key = row["lot"], row["location"]
        row.update(
            origins=refs[key],
            movement_counts=sizes[key],
            trace_required=any((n or 0) > 128 for n in sizes[key].values()),
        )
    for key in sorted(different):
        amounts = {
            name + "_ea": balances[name].get(key, 0) if name in balances else None
            for name in ("expected", "replayed", "observed")
        }
        rows.append(
            dict(
                lot=key[0],
                location=key[1],
                **amounts,
                origins=refs[key],
                movement_counts=sizes[key],
                trace_required=any((n or 0) > 128 for n in sizes[key].values()),
            )
        )
    return dict(
        part=part,
        scale=p.parts[part].scale,
        history_compared=history,
        first=asdict(both) if both else None,
        event_origins=_event_origins(store, part, both),
        first_divergence=both.event if both else None,
        views=list(balances),
        findings=rows,
        control_view=control_view,
        control_differences=controls,
    )


def _rejected(folder, p, role):
    """Find the first rejection in file order regardless of the backend's insert batch."""
    meta = p.files[role]
    stats = ReadStats()
    with closing(sqlite3.connect("")) as db:
        db.execute("CREATE TABLE seen(part,key1,key2,ref,PRIMARY KEY(part,key1,key2)) WITHOUT ROWID")
        transformed = 0
        try:
            for _, part, row in facts(folder, p, role, stats=stats):
                if row is not None:
                    key = (
                        (part, row.event, "")
                        if isinstance(row, Movement)
                        else (part, row.lot, row.location)
                    )
                    try:
                        db.execute("INSERT INTO seen VALUES(?,?,?,?)", (*key, row.ref))
                    except sqlite3.IntegrityError:
                        prior = db.execute(
                            "SELECT ref FROM seen WHERE part=? AND key1=? AND key2=?", key
                        ).fetchone()[0]
                        stats.read -= 1
                        stats.transformed = transformed
                        return stats.report(
                            meta, stopped=True, rejected=1
                        ), f"duplicate {role} identity at {prior} and {row.ref}"
                transformed = stats.transformed
        except InputError as exc:
            return stats.report(
                meta, stopped=True, rejected=int(str(exc).startswith(role + ".csv#record="))
            ), str(exc)
    raise InputError(f"Unable to reproduce failed {role} input. Freeze a stable export")


def _compare(folder, p, hashes, store, report, plan):
    gaps = report["issues"]
    if p.authority is None:
        gaps.append("Missing independent unit authority.json")
    if p.operations_required and "operations.json" not in hashes:
        gaps.append("Missing required operations.json")
    usable = True
    history = True
    complete = set()
    for role in ROLES:
        meta = p.files[role]
        name = role + ".csv"
        if meta is None or name not in hashes:
            gaps.append(f"{name} unavailable")
            report["counts"][role] = None
            if role == "target":
                history = False
            else:
                usable = False
            continue
        if "sha256" in meta and hashes[name] != meta["sha256"]:
            raise InputError(f"{name} differs from its declared SHA-256")
        try:
            counts = store.load(folder, p, role)
        except CheckpointError:
            raise
        except InputError as exc:
            report["counts"][role], reason = _rejected(folder, p, role)
            raise InputError(reason) from exc
        report["counts"][role] = counts
        if not meta["complete"] or counts["read"] != meta["rows"]:
            gaps.append(f"{name} incomplete. Declared {meta['rows']} rows, read {counts['read']}")
            if role == "target":
                history = False
            else:
                usable = False
        else:
            complete.add(role)
    if usable:
        for part in sorted(p.parts):
            anchor = plan.anchors.get(part) if plan and history else None
            report["parts"].append(
                store.partition(part, lambda: _part_report(store, p, part, history, anchor))
            )
    else:
        report["available_checks"] = [
            check
            for part in sorted(p.parts)
            if (check := _available(store, p, part, complete)) is not None
        ]
    if "operations.json" in hashes:
        orders = decode((folder / "operations.json").read_bytes())
        report["operations"] = reconcile_orders(p, store, complete, orders, gaps)
    partial = report.get("available_checks", [])
    different = (
        any(r["agreement"] == "different" for r in report["parts"])
        or bool(report.get("operations", {}).get("findings"))
        or any(r["first"] or r["findings"] or r["control_differences"] for r in partial)
    )
    report["agreement"] = (
        "different"
        if different
        else "equal_where_observed"
        if gaps and (usable or partial or report.get("operations", {}).get("records"))
        else ("unknown" if gaps else "equal")
    )
    report["outcome"] = "incomplete" if gaps else "review" if different else "match"
    report["coverage"] = "incomplete" if gaps else "complete"


def compare_exports(
    folder: Path | str, *, engine: str = "reference", work=None, progress=None, chunk_size=50000
) -> dict:
    """Reconcile one frozen export folder. Fail closed on missing or invalid evidence."""
    return _calculate(folder, engine, work, progress, chunk_size)


class _ObserverError(Exception):
    """Isolate caller exceptions from malformed input diagnostics."""


def _retain_controls(folder, p, result):
    """A rejected CSV cannot erase independently readable contractual terms."""
    try:
        data = decode((folder / "operations.json").read_bytes())
        # No stock feed is trusted here. Discard observations and resolutions.
        orders = reconcile_orders(p, None, set(), data, [])
    except (ValueError, OverflowError) as exc:
        details = "" if str(exc) in result["issues"] else f" {exc}"
        result["issues"].append(f"Cannot establish order controls for a retest.{details}")
    else:
        result["retained_orders"] = order_controls(orders)


def _calculate(folder, engine, work, progress, chunk_size, plan=None, predecessor=None):
    folder = Path(folder)
    if engine not in ("reference", "sqlite"):
        raise InputError(f"Unsupported engine {engine!r}")
    if type(chunk_size) is not int or chunk_size < 1:
        raise InputError("Chunk size must be a positive integer")
    if engine == "reference" and work is not None:
        raise InputError("Checkpoint requires the SQLite engine")
    hashes = fingerprint(folder)

    def notify(stage, key):
        try:
            progress(stage, key)
        except (ValueError, OverflowError) as exc:
            raise _ObserverError from exc

    result = {
        "schema": "reconciliation/1",
        "outcome": "invalid",
        "coverage": "invalid",
        "agreement": "unknown",
        "parts": [],
        "counts": {},
        "issues": [],
    }
    p = None
    try:
        p = profile(folder)
        result.update(
            scope=p.scope,
            cutoff=p.cutoff,
            mapping_revision=p.mapping_revision,
            authority=p.authority,
            declared_parts=sorted(p.parts),
            operations_required=p.operations_required,
            operations_ids=sorted(p.operations_ids),
            independent_close=sorted(p.checks),
            control_digests={
                part: _control_digest(rows, p.parts[part]) for part, rows in p.checks.items()
            },
            dimensions={
                name: {"locations": sorted(rule.locations), "lots": sorted(rule.lots)}
                for name, rule in p.parts.items()
            },
        )
        backend = (
            Memory()
            if engine == "reference"
            else Index(
                folder, hashes, work, notify if progress is not None else None, chunk_size, predecessor
            )
        )
        with backend as store:
            _compare(folder, p, hashes, store, result, plan)
    except _ObserverError as exc:
        raise exc.__cause__ from None
    except CheckpointError:
        raise
    except (ValueError, OverflowError) as exc:
        result["issues"].append(str(exc))
        result.pop("available_checks", None)
        result.update(parts=[], outcome="invalid", agreement="unknown", coverage="invalid")
        if p is not None and "operations.json" in hashes:
            _retain_controls(folder, p, result)
    if hashes != fingerprint(folder):
        raise InputError("Export changed during the run. Freeze it and retry")
    return result
