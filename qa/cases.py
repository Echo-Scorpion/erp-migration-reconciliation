"""Hand-derived inventory families. Deliberately imports no comparison implementation.

Closed forms name the entire expected state. No replay, normalization routines or
golden files from the application are used to populate the answer key.
"""

from copy import deepcopy
from dataclasses import dataclass
from random import Random

CUTOFF = "2027-02-18T12:00:00Z"
TIMES = [f"2027-02-18T11:{i:02d}:00Z" for i in range(12)]
FAMILIES = (
    "equal",
    "bin",
    "lot",
    "restored",
    "stale",
    "missing",
    "additional",
    "units",
    "snapshot",
    "blind_equal",
    "empty",
    "timestamp",
    "after",
    "transit",
    "observed",
    "identifier",
)


@dataclass
class Case:
    packet: dict
    expected: dict
    source_close: dict
    target_close: dict | None


def rows(state: dict):
    return [{"lot": lot, "location": location, "ea": v} for (lot, location), v in state.items()]


def key(part, src, tgt, obs, status, first):
    diff = []
    for lot, loc in sorted(set(src) | set(tgt or {}) | set(obs)):
        k = (lot, loc)
        x, y = src.get(k, 0), obs.get(k, 0)
        z = tgt.get(k, 0) if tgt is not None else None
        if x != y or z is not None and z != x:
            diff.append(dict(lot=lot, location=loc, expected_ea=x, replayed_ea=z, observed_ea=y))
    return dict(
        status=status,
        part=part,
        expected_total_ea=sum(src.values()),
        observed_total_ea=sum(obs.values()),
        first_divergence=first,
        differences=diff,
    )


def specimen(family: str, k: int) -> Case:
    """Two cartons arrive. A partial transfer may be misdirected or reversed."""
    rng = Random(7200 + k)
    part = f"{k + 1:05}"
    lot = f"L{k % 5}"
    second = f"M{k % 5}"
    A, B, C = rng.sample(["A1", "A2", "D1", "D3", "B4", "K2", "J5"], 3)
    a, b, c = (lot, A), (lot, B), (lot, C)
    factor = rng.randint(6, 30)
    initial = rng.randint(2, 12)
    n = initial + 2 * factor
    q = rng.randrange(1, factor)
    ids = [f"M{i:04}" for i in rng.sample(range(10, 9950), 10)]

    def move(i, src, dst, qty, unit="EA"):
        return {
            "at": TIMES[i],
            "event": ids[i],
            "lot": lot,
            "from": src,
            "to": dst,
            "qty": qty,
            "unit": unit,
        }

    receipt = move(3, None, A, 2, "BOX")
    received = move(3, None, A, 2 * factor)
    ship = move(5, A, B, q)
    source = [receipt, ship]
    target = [received, ship.copy()]
    src = {a: n - q, b: q}
    tgt = src.copy()
    observed = None
    status = "review"
    first = ids[5]
    opening = {a: initial}
    if family == "equal":
        status, first = "match", None
    elif family == "bin":
        target[1]["to"] = C
        tgt = {a: n - q, c: q}
    elif family == "lot":
        source = [move(3, None, B, q)]
        target = [dict(source[0], lot=second)]
        src = {a: initial, b: q}
        tgt = {a: initial, (second, B): q}
        first = ids[3]
    elif family == "restored":
        target[1]["to"] = C
        source.append(move(7, B, A, q))
        target.append(move(7, C, A, q))
        src = tgt = {a: n}
    elif family == "stale":
        source.append(move(7, B, None, q))
        target.append(move(7, B, None, q))
        observed = {a: n - q, b: q}
        src = tgt = {a: n - q}
        first = None
    elif family == "missing":
        target.pop()
        tgt = {a: n}
    elif family == "additional":
        target.append(move(8, B, C, q))
        tgt = {a: n - q, c: q}
        first = ids[8]
    elif family == "units":
        target[0]["qty"] = 2
        tgt = {a: initial + 2 - q, b: q}
        first = ids[3]
    elif family in ("snapshot", "blind_equal"):
        observed = {a: n - q, c: q} if family == "snapshot" else src.copy()
        tgt = target = None
        status, first = "snapshot_only", None
    elif family == "empty":
        target = []
        tgt = opening.copy()
        first = ids[3]
    elif family == "timestamp":
        target[1]["at"] = TIMES[6]
    elif family == "after":
        target.append(dict(move(8, B, C, q), at="2027-02-18T12:00:01Z"))
        status, first = "match", None
    elif family == "transit":
        source[1] = target[1] = dict(ship, to="TRANSIT", at=CUTOFF)
        source.append(dict(move(8, "TRANSIT", B, q), at="2027-02-18T12:00:01Z"))
        src = tgt = {a: n - q, (lot, "TRANSIT"): q}
        status, first = "match", None
    elif family == "observed":
        observed = {a: n - q, c: q}
        first = None
    elif family == "identifier":
        target[1]["event"] = ids[2]
        first = min(ids[5], ids[2])
    else:
        raise ValueError(family)
    if observed is None:
        observed = tgt.copy()
    # A common two-step prefix adds work without changing opening quantities.
    if k % 2:
        prefix = [move(0, A, C, 1), move(1, C, A, 1)]
        source = prefix + source
        if target:
            target = deepcopy(prefix) + target
        elif target == []:
            # A known empty target already disagrees at the first prefix transfer.
            first = ids[0]
    rng.shuffle(source)
    if target:
        rng.shuffle(target)
    packet = dict(
        part=part,
        cutoff=CUTOFF,
        units={"EA": 1, "BOX": factor},
        opening=rows(opening),
        source=source,
        target=target,
        observed=rows(observed),
    )
    return Case(packet, key(part, src, tgt, observed, status, first), src, tgt)


def cases(variants=16, seed=456):
    rng = Random(seed)
    order = [(family, i) for family in FAMILIES for i in range(variants)]
    rng.shuffle(order)
    for i, (family, _) in enumerate(order):
        yield specimen(family, i)


def transform(packet, answer, rng, serial):
    """Carry the supplied answer through a bijective relabeling and exact scaling."""
    from datetime import datetime, timedelta

    p, expected = deepcopy(packet), deepcopy(answer)
    part = f"00{serial:05}"
    p["part"] = part
    offset = timedelta(seconds=rng.randrange(-1000000, 1000000))
    multiplier = rng.randint(2, 40)
    salt = f"R{rng.randrange(100000):05}"
    neutral = rng.randint(3, 19)

    def shift(text):
        return (datetime.fromisoformat(text) + offset).strftime("%Y-%m-%dT%H:%M:%SZ")

    def lot(text):
        return salt + "/lot-" + text

    def loc(text):
        return None if text is None else salt + "/bin-" + text

    def event(text):
        return salt + "-" + text if text is not None else None

    p["cutoff"] = shift(p["cutoff"])
    for role in ("source", "target"):
        if p[role] is None:
            continue
        for m in p[role]:
            m["event"] = event(m["event"])
            m["lot"] = lot(m["lot"])
            m["from"], m["to"] = loc(m["from"]), loc(m["to"])
            m["qty"] *= multiplier
            m["at"] = shift(m["at"])
        # An unseen, unapproved unit lies after cutoff. It has no effect.
        late = (datetime.fromisoformat(p["cutoff"]) + timedelta(seconds=1)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        p[role].append(
            {
                "at": late,
                "event": "future-" + role,
                "lot": "reserve",
                "from": None,
                "to": "HOLD",
                "unit": "missing",
                "qty": 1,
            }
        )
        rng.shuffle(p[role])
    for role in ("opening", "observed"):
        for b in p[role]:
            b["lot"], b["location"] = lot(b["lot"]), loc(b["location"])
            b["ea"] *= multiplier
        p[role].append({"lot": "reserve", "location": "HOLD", "ea": neutral})
        rng.shuffle(p[role])
    if expected["status"] == "invalid":
        expected["event"] = event(expected["event"])
    else:
        expected["part"] = part
        expected["first_divergence"] = event(expected["first_divergence"])
        for k in ("expected_total_ea", "observed_total_ea"):
            expected[k] = expected[k] * multiplier + neutral
        for b in expected["differences"]:
            b["lot"], b["location"] = lot(b["lot"]), loc(b["location"])
            for k in ("expected_ea", "replayed_ea", "observed_ea"):
                if b[k] is not None:
                    b[k] *= multiplier
    return p, expected
