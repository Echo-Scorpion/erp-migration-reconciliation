"""Reuse an observed closing only for the exact, previously reconciled prefix.

Input is a complete frozen history, not an assumed append-only feed. This still
scans the history to catch deletions, late arrivals and edits at the old cutoff.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from .exports import LEDGERS, ROLES, Profile, ReadStats, facts, profile
from .inventory import Balances
from .validation import InputError, canonical


@dataclass(frozen=True, slots=True)
class Anchor:
    cutoff: str
    opening: Balances


@dataclass(slots=True)
class Plan:
    anchors: dict[str, Anchor] = field(default_factory=dict)
    rows: list[dict] = field(default_factory=list)

    def choose(self, part, reasons, new_rows=None):
        self.rows.append(
            {
                "part": part,
                "method": "full" if reasons else "incremental",
                "reasons": reasons,
                "new_rows": new_rows,
            }
        )


def _window(root: Path, p: Profile, cutoff: str):
    hashes = {part: {role: sha256() for role in ("opening", *LEDGERS)} for part in p.parts}
    new = {part: {role: 0 for role in LEDGERS} for part in p.parts}
    for role in ("opening", *LEDGERS):
        stats = ReadStats()
        for _, part, row in facts(root, p, role, stats=stats):
            if row is None:
                continue
            if role == "opening":
                key = [row.lot, row.location, row.ea]
            elif row.at > cutoff:
                new[part][role] += 1
                continue
            else:
                key = [row.at, row.event, row.lot, row.src, row.dst, row.ea]
            # File order is conservative. Reordering triggers full replay.
            hashes[part][role].update(canonical(key))
        if stats.read != p.files[role]["rows"]:
            raise InputError("Incomplete prefix")
    return hashes, new


def _prepare(previous: Path, old_report, current: Path, p: Profile):
    parts = sorted(p.parts)
    plan = Plan()
    if old_report["outcome"] != "match":
        for part in parts:
            plan.choose(part, ["unverified_predecessor"])
        return plan
    if p.authority is None or any(
        not p.files[r] or not p.files[r]["complete"] or not (current / (r + ".csv")).is_file()
        for r in ROLES
    ):
        for part in parts:
            plan.choose(part, ["incomplete_input"])
        return plan
    old = profile(previous)
    through = old.cutoff
    old_hashes, _ = _window(previous, old, through)
    hashes, new = _window(current, p, through)
    prior = {row["decision"]["part"]: row for row in old_report["parts"]}
    policies_changed = (
        p.mapping_revision != old.mapping_revision
        or old.authority != p.authority
        or p.revisions != old.revisions
        or any(p.files[r].get("maps", {}) != old.files[r].get("maps", {}) for r in ROLES)
    )
    for part in parts:
        if part not in prior:
            plan.choose(part, ["new_part"], new[part])
            continue
        if policies_changed or old.parts[part] != p.parts[part]:
            plan.choose(part, ["policy_changed"], new[part])
            continue
        reasons = [
            role + "_prefix_changed"
            for role in ("opening", *LEDGERS)
            if hashes[part][role].digest() != old_hashes[part][role].digest()
        ]
        record = prior[part]
        close = record["closing"]
        if (
            record["decision"]["status"] != "match"
            or record["agreement"] != "equal"
            or close["expected"] != close["observed"]
            or close["replayed"] != close["observed"]
        ):
            reasons.append("unverified_close")
        if not reasons:
            opening = {(b["lot"], b["location"]): b["ea"] for b in close["observed"]}
            plan.anchors[part] = Anchor(through, opening)
        plan.choose(part, reasons, new[part])
    return plan


def prepare(previous: Path, old_report: dict, current: Path) -> Plan:
    """Invalid evidence must go through normal input diagnostics, never a shortcut."""
    try:
        p = profile(current)
    except ValueError:
        return Plan()
    try:
        return _prepare(previous, old_report, current, p)
    except ValueError:
        plan = Plan()
        for part in sorted(p.parts):
            plan.choose(part, ["prefix_unavailable"])
        return plan
