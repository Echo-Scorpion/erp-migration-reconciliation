"""Small reference backend. Replays each side in memory for direct inspection."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

from .exports import Balance, Profile, ReadStats, facts
from .inventory import Balances, Divergence, Movement, replay
from .validation import InputError


@dataclass(slots=True)
class State:
    expected: Balances
    replayed: Balances | None
    observed: Balances
    first: Divergence | None


class Memory:
    def __init__(self):
        self.books: dict[tuple[str, str], dict[str, Movement]] = defaultdict(dict)
        self.snapshots: dict[tuple[str, str], dict[tuple[str, str], Balance]] = defaultdict(dict)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def load(self, folder: Path, profile: Profile, role: str) -> dict:
        stats = ReadStats()
        for _, part, entry in facts(folder, profile, role, stats=stats):
            if entry is None:
                continue
            elif isinstance(entry, Movement):
                book = self.books[part, role]
                if entry.event in book:
                    raise InputError(
                        f"duplicate event {entry.event!r} at {book[entry.event].ref} and {entry.ref}"
                    )
                book[entry.event] = entry
            else:
                snapshot = self.snapshots[part, role]
                if entry.key in snapshot:
                    raise InputError(
                        f"duplicate balance {entry.key} at {snapshot[entry.key].ref} and {entry.ref}"
                    )
                snapshot[entry.key] = entry
        return stats.report(profile.files[role])

    def movements(self, part: str, role: str):
        return self.books[part, role].values()

    def event(self, part: str, role: str, event: str) -> Movement | None:
        return self.books[part, role].get(event)

    def balances(self, part: str, role: str):
        return self.snapshots[part, role]

    def first_difference(self, part):
        a, b = [
            sorted(self.movements(part, role), key=lambda m: m.order) for role in ("source", "target")
        ]
        return next((Divergence(x, y) for x, y in zip_longest(a, b) if x != y), None)

    def ledger(self, part, role):
        opening = {k: b.ea for k, b in self.balances(part, "opening").items()}
        return replay(opening, sorted(self.movements(part, role), key=lambda m: m.order))

    def calculate(self, part: str, history: bool, anchor=None) -> State:
        opening = (
            anchor.opening if anchor else {k: b.ea for k, b in self.balances(part, "opening").items()}
        )
        observed = {k: b.ea for k, b in self.balances(part, "observed").items()}

        def ordered(role):
            return sorted(
                (m for m in self.movements(part, role) if not anchor or m.at > anchor.cutoff),
                key=lambda m: m.order,
            )

        source = ordered("source")
        expected = replay(opening, source)
        if not history:
            return State(expected, None, observed, None)
        target = ordered("target")
        first = next((Divergence(a, b) for a, b in zip_longest(source, target) if a != b), None)
        return State(expected, replay(opening, target), observed, first)

    def partition(self, part, calculate):
        return calculate()
