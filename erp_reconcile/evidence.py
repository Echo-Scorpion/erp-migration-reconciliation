"""Structured evidence separate from the legacy wire decision."""

from __future__ import annotations

from dataclasses import asdict
from typing import Callable

from .inventory import Decision, InvalidUnit, Key, reconcile


def describe(result: Decision, origins: Callable[[Key], dict], *, prefix: str = "") -> dict:
    data = result.to_dict()
    agreement = (
        "different"
        if result.first or result.differences
        else ("equal" if result.status == "match" else "equal_where_observed")
    )
    first = asdict(result.first) if result.first else None
    if first:
        for event in first.values():
            if event:
                event["ref"] = prefix + event["ref"]
    findings = []
    for d in result.differences:
        refs = origins((d.lot, d.location))
        findings.append(
            {**asdict(d), "origins": refs, "basis": "exported" if refs["observed"] else "implicit_zero"}
        )
    return {
        "decision": data,
        "first": first,
        "findings": findings,
        "agreement": agreement,
        "coverage": "snapshot_only" if result.status == "snapshot_only" else "complete",
    }


def explain(packet: dict) -> dict:
    """Return a decision plus JSON pointer evidence for the original input."""
    result = reconcile(packet)
    if isinstance(result, InvalidUnit):
        index = next(
            i
            for i, row in enumerate(packet[result.side])
            if row["event"] == result.event and row["at"] <= packet["cutoff"]
        )
        return {
            "decision": result.to_dict(),
            "agreement": "unknown",
            "coverage": "invalid",
            "error_origin": f"input.json#/{result.side}/{index}",
        }
    targets = {
        (d.lot, d.location): {
            "opening": [],
            "source": [],
            "target": None if packet["target"] is None else [],
            "observed": [],
        }
        for d in result.differences
    }
    counts = {}
    event_origins = {"source": None, "target": None} if result.first else None
    for role in ("opening", "source", "target", "observed"):
        rows = packet[role]
        if rows is None:
            counts[role] = None
            continue
        ignored = 0
        for i, row in enumerate(rows):
            if "at" in row and row["at"] > packet["cutoff"]:
                ignored += 1
                continue
            if event_origins and row.get("event") == result.first_divergence:
                event_origins[role] = f"input.json#/{role}/{i}"
            for location in {row.get("location"), row.get("from"), row.get("to")}:
                key = row["lot"], location
                if key in targets:
                    targets[key][role].append(f"input.json#/{role}/{i}")
        counts[role] = {"included": len(rows) - ignored, "after_cutoff": ignored}
    return {
        **describe(result, targets.__getitem__, prefix="input.json#"),
        "event_origins": event_origins,
        "cutoff": packet["cutoff"],
        "counts": counts,
        "unit_factors": packet["units"].copy(),
    }
