"""Pure stock decisions. No file names, databases or ERP clients are consulted."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from itertools import zip_longest
from typing import Iterable, Literal

from .validation import InputError, array, fields, instant, integer, label, part_id

inventory_v1 = "inventory-v1"
type Key = tuple[str, str]
type Balances = dict[Key, int]


@dataclass(frozen=True, slots=True, order=True)
class Movement:
    at: str
    event: str
    lot: str
    src: str | None
    dst: str | None
    ea: int
    # Origins are evidence, never part of semantic equality.
    ref: str = field(default="", compare=False)

    @property
    def order(self) -> tuple[str, str]:
        return self.at, self.event


@dataclass(frozen=True, slots=True)
class Divergence:
    source: Movement | None
    target: Movement | None

    @property
    def event(self) -> str:
        return min(m.order for m in (self.source, self.target) if m is not None)[1]


@dataclass(frozen=True, slots=True)
class Difference:
    lot: str
    location: str
    expected_ea: int
    replayed_ea: int | None
    observed_ea: int


@dataclass(frozen=True, slots=True)
class InvalidUnit:
    side: str
    event: str
    status: Literal["invalid"] = field(default="invalid", init=False)
    code: Literal["unknown_unit"] = field(default="unknown_unit", init=False)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Decision:
    status: Literal["snapshot_only", "review", "match"]
    part: str
    expected_total_ea: int
    observed_total_ea: int
    first: Divergence | None
    differences: tuple[Difference, ...]

    @property
    def first_divergence(self) -> str | None:
        return self.first.event if self.first else None

    def to_dict(self) -> dict:
        return dict(
            status=self.status,
            part=self.part,
            expected_total_ea=self.expected_total_ea,
            observed_total_ea=self.observed_total_ea,
            first_divergence=self.first_divergence,
            differences=[asdict(d) for d in self.differences],
        )


def balances(rows, side: str) -> Balances:
    out = {}
    for i, row in enumerate(array(rows, side)):
        ref = f"/{side}/{i}"
        fields(row, "lot location ea", ref)
        key = (label(row["lot"], ref + "/lot"), label(row["location"], ref + "/location"))
        if key in out:
            raise InputError(f"{ref} duplicate balance for {key!r}")
        out[key] = integer(row["ea"], ref + "/ea")
    return out


def normalize(rows, side: str, cutoff: str, units: dict) -> list[Movement] | InvalidUnit:
    selected = []
    seen = set()
    for i, row in enumerate(array(rows, side)):
        ref = f"/{side}/{i}"
        fields(row, "at event lot from to qty unit", ref)
        at = instant(row["at"], ref + "/at")
        if at > cutoff:
            continue
        event = label(row["event"], ref + "/event")
        if event in seen:
            raise InputError(f"{ref} duplicate {side} event {event!r}")
        seen.add(event)
        selected.append((at, event, ref, row))
    result = []
    for at, event, ref, row in sorted(selected):
        lot = label(row["lot"], ref + "/lot")
        src, dst = row["from"], row["to"]
        if src is not None:
            label(src, ref + "/from")
        if dst is not None:
            label(dst, ref + "/to")
        if src is None and dst is None:
            raise InputError(f"{ref} requires at least one inventory endpoint")
        qty = integer(row["qty"], ref + "/qty", 1)
        unit = label(row["unit"], ref + "/unit")
        if unit not in units:
            return InvalidUnit(side, event)
        result.append(Movement(at, event, lot, src, dst, qty * units[unit], ref))
    return result


def apply(state: Balances, move: Movement) -> None:
    if move.src is not None:
        key = move.lot, move.src
        state[key] = state.get(key, 0) - move.ea
    if move.dst is not None:
        key = move.lot, move.dst
        state[key] = state.get(key, 0) + move.ea


def replay(opening: Balances, movements: Iterable[Movement]) -> Balances:
    state = opening.copy()
    for move in movements:
        apply(state, move)
    return state


def compare_closes(
    part: str, expected: Balances, target: Balances | None, observed: Balances, first: Divergence | None
) -> Decision:
    differences = []
    keys = expected.keys() | observed.keys()
    if target is not None:
        keys.update(target)
    for key in sorted(keys):
        a, b = expected.get(key, 0), observed.get(key, 0)
        t = target.get(key, 0) if target is not None else None
        if a != b or (t is not None and t != a):
            differences.append(Difference(*key, a, t, b))
    if target is None:
        first = None
        status = "snapshot_only"
    else:
        status = "review" if first or differences else "match"
    return Decision(
        status, part, sum(expected.values()), sum(observed.values()), first, tuple(differences)
    )


def reconcile(packet: dict, *, policy: str = inventory_v1) -> Decision | InvalidUnit:
    """Compare one complete v1 packet. The caller retains ownership of all inputs."""
    if policy != inventory_v1:
        raise InputError(f"Unsupported inventory policy {policy!r}")
    fields(packet, "part cutoff units opening source target observed", "packet")
    part = part_id(packet["part"], "/part")
    cutoff = instant(packet["cutoff"], "/cutoff")
    units = packet["units"]
    if not isinstance(units, dict):
        raise InputError("/units requires an object")
    for unit, factor in units.items():
        label(unit, "/units/key")
        integer(factor, f"/units/{unit}", 1)
    opening = balances(packet["opening"], "opening")
    observed = balances(packet["observed"], "observed")
    source = normalize(packet["source"], "source", cutoff, units)
    if isinstance(source, InvalidUnit):
        return source
    expected = replay(opening, source)
    if packet["target"] is None:
        return compare_closes(part, expected, None, observed, None)
    target = normalize(packet["target"], "target", cutoff, units)
    if isinstance(target, InvalidUnit):
        return target
    first = next((Divergence(a, b) for a, b in zip_longest(source, target) if a != b), None)
    return compare_closes(part, expected, replay(opening, target), observed, first)
