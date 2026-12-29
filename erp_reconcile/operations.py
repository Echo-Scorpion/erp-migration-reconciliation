"""Independent business document checks. A document never posts a stock movement."""

from __future__ import annotations

import re
from collections import defaultdict
from fractions import Fraction
from hashlib import sha256

from .exports import LEDGERS, ROLES, Profile
from .inventory import Movement
from .production import finish_production, production
from .purchasing import purchase, recoveries
from .validation import InputError, array, canonical, fields, instant, label, part_id


class Checks:
    """Tie a separately issued document to exact, already normalized evidence."""

    def __init__(self, profile: Profile, store, complete, documents_complete, gaps):
        self.profile = profile
        self.store = store
        self.documents_complete = documents_complete
        self.ledgers = tuple(side for side in LEDGERS if side in complete)
        self.can_confirm_receipt = (
            documents_complete and set(ROLES) <= complete and profile.authority is not None
        )
        self.document = None
        self.gaps = gaps
        self.gap_records = []
        self.claims = {}
        self.allocations = {}
        self.records = []
        self.findings = []
        self.totals = defaultdict(int)
        self.keys = defaultdict(list)
        self.refs = []
        self.requests = set()
        self.proofs = {}
        self.controls = defaultdict(set)

    def quantity(self, part, ticks):
        return str(Fraction(ticks, 10 ** self.rule(part).scale))

    def retain(self, kind, *terms):
        """Stable contractual assertions survive retests, even when document order changes."""
        self.controls[self.document].add(sha256(canonical([kind, *terms])).hexdigest())

    def rule(self, part):
        if part_id(part, "part") not in self.profile.parts:
            raise InputError(f"operations.json undeclared part {part!r}")
        return self.profile.parts[part]

    def lot(self, part, value):
        if label(value, "lot") not in self.rule(part).lots:
            raise InputError(f"operations.json undeclared lot {value!r} for {part}")
        return value

    def location(self, part, value):
        if label(value, "location") not in self.rule(part).locations:
            raise InputError(f"operations.json undeclared location {value!r} for {part}")
        return value

    def amount(self, part, value, where, *, allow_zero=False):
        n = self.rule(part).ticks(label(value, where))
        if n < 0 or not allow_zero and n == 0:
            raise InputError(
                f"{where} requires a {'nonnegative' if allow_zero else 'positive'} quantity"
            )
        return n

    def finding(self, code, part, detail, origins, event=None, *, stock_key=None):
        item = {"code": code, "part": part, "detail": detail, "origins": list(dict.fromkeys(origins))}
        if stock_key is not None:
            item["lot"], item["location"] = stock_key
        elif self.document is not None:
            item["document"] = self.document
        if event is not None:
            item["event"] = event
        self.findings.append(item)

    def gap(self, part, detail, origin, event=None):
        """Keep document identity separate from the row number in this export."""
        record = dict(
            index=len(self.gaps), document=self.document, part=part, detail=detail, origins=origin
        )
        if event is not None:
            record["event"] = event
        self.gap_records.append(record)
        self.gaps.append(f"{self.document} · {detail} at {origin}")

    def future_event(self, part, event, at, path, entry, *, route=None):
        """An excluded ticket still contradicts a journal that already posted its ID."""
        # Preserve the ticket without resolving a future unit revision or applying
        # any quantity to this cutoff. Equivalent decimal spellings are harmless.
        terms = entry.copy()
        for name in ("qty", "ea"):
            value = terms.get(name)
            if isinstance(value, str) and re.fullmatch(r"[0-9]{1,30}(?:\.[0-9]{1,18})?", value):
                whole, _, tail = value.partition(".")
                tail = tail.rstrip("0")
                terms[name] = str(int(whole)) + ("." + tail if tail else "")
        # The production reader checks and retains each scheduled input separately.
        terms.pop("inputs", None)
        self.retain("scheduled", part, event, at, route, terms)
        key = part, event
        if key in self.claims:
            raise InputError(f"{path} duplicates the event at {self.claims[key]}")
        self.claims[key] = path
        for side in self.ledgers:
            found = self.store.event(part, side, event)
            if found:
                self.refs.append(found.ref)
                self.finding(
                    side + "_early",
                    part,
                    f"{event} is due at {at}. {side.title()} already includes it at {found.at}.",
                    [path, found.ref],
                    event,
                )

    def leg(self, entry, part, lot, src, dst, path, *, quantity=None):
        """Return the stated movement if in period, even when actuals disagree."""
        lot = self.lot(part, lot)
        for value in (src, dst):
            if value is not None:
                self.location(part, value)
        if src == dst:
            raise InputError(f"{path} requires distinct endpoints")
        event = label(entry["event"], path + "/event")
        at = instant(entry["at"], path + "/at")
        if at > self.profile.cutoff:
            self.future_event(part, event, at, path, entry, route=(lot, src, dst))
            return None
        n = self.amount(part, entry["ea"], path + "/ea") if quantity is None else quantity
        if n <= 0:
            raise InputError(f"{path} requires a positive amount")
        key = (part, event)
        if key in self.claims:
            raise InputError(f"{path} duplicates the event at {self.claims[key]}")
        self.claims[key] = path
        expected = Movement(at, event, lot, src, dst, n, path)
        self.retain("leg", part, event, at, lot, src, dst, self.quantity(part, n))
        for side in self.ledgers:
            found = self.store.event(part, side, event)
            if found:
                self.refs.append(found.ref)
            if found != expected:

                def describe(m):
                    if m is None:
                        return "absent from the complete journal"
                    return f"{m.at} · {m.lot} · {m.src or 'Outside'} → {m.dst or 'Outside'} · {self.rule(part).display(m.ea)} EA"

                self.finding(
                    side + "_leg",
                    part,
                    f"{event} expected {describe(expected)}. {side.title()} shows {describe(found)}.",
                    [path, found.ref] if found else [path, side + ".csv"],
                    event,
                )
        return expected

    def compare(self, part, expected, observed, path):
        """An omitted observation stays unknown, even if the expected value is zero."""
        if observed is None:
            self.gap(part, "Missing observations", path)
            return None
        fields(observed, "", path, " ".join(expected))
        values = {}
        for name, n in expected.items():
            origin = path + "/" + name
            if observed.get(name) is None:
                self.gap(part, f"Missing observation for {name}", origin)
                values[name] = None
                continue
            rule = self.rule(part)
            got = rule.ticks(label(observed[name], origin))
            values[name] = got
            if n != got:
                self.finding(
                    name,
                    part,
                    f"{name.replace('_', ' ')} expected {rule.display(n)} EA, observed {rule.display(got)} EA.",
                    [origin, *self.refs],
                )
        return values

    def dedicated_balance(self, kind, part, lot, location, amount):
        key = kind, part, lot, location
        self.totals[key] += amount
        self.keys[key].extend(self.refs)

    def check_balances(self):
        stock = {}
        for key, expected in sorted(self.totals.items()):
            kind, part, lot, loc = key
            if part not in stock:
                stock[part] = self.store.balances(part, "observed")
            row = stock[part].get((lot, loc))
            n = row.ea if row else 0
            if expected != n:
                rule = self.rule(part)
                self.finding(
                    kind + "_stock",
                    part,
                    f"{lot} at {loc} expected {rule.display(expected)} EA, observed {rule.display(n)} EA.",
                    [*self.keys[key], row.ref if row else "observed.csv"],
                    stock_key=(lot, loc),
                )

    def record(self, doc, kind, summary, **values):
        self.records.append(
            dict(id=doc["id"], kind=kind, summary=summary, origins=list(self.refs), **values)
        )


def transfer(checks, doc, path):
    fields(doc, "id part lot from transit to dispatch receipts observed", path)
    part = doc["part"]
    lot = checks.lot(part, doc["lot"])
    src, transit, dst = [checks.location(part, doc[k]) for k in ("from", "transit", "to")]
    if len({src, transit, dst}) != 3:
        raise InputError(f"{path} requires distinct dispatch, transit and destination locations")
    checks.retain("transfer", part, lot, src, transit, dst)
    dispatch = fields(doc["dispatch"], "event at ea", path + "/dispatch")
    sent = checks.leg(dispatch, part, lot, src, transit, path + "/dispatch")
    shipped = sent.ea if sent else 0
    received = 0
    for i, receipt in enumerate(array(doc["receipts"], path + "/receipts")):
        row = path + f"/receipts/{i}"
        fields(receipt, "event at ea", row)
        delivered = checks.leg(receipt, part, lot, transit, dst, row)
        if delivered:
            received += delivered.ea
            if sent is None or sent.order > delivered.order:
                checks.finding(
                    "receipt_before_dispatch",
                    part,
                    "A receipt precedes the stated dispatch.",
                    [row, path + "/dispatch", *checks.refs],
                    delivered.event,
                )
    pending = shipped - received
    if pending < 0:
        checks.finding("over_receipt", part, "More received than dispatched.", checks.refs)
    expected = dict(shipped=shipped, received=received, in_transit=pending)
    observed = checks.compare(part, expected, doc["observed"], path + "/observed")
    checks.dedicated_balance("transit", part, lot, transit, pending)
    show = checks.rule(part).display
    checks.record(
        doc,
        "transfer",
        f"{src} → {dst} · {show(shipped)} dispatched · {show(received)} received · {show(pending)} in transit",
        part=part,
        lot=lot,
        expected=expected,
        observed=observed,
    )


def order_controls(operations):
    """Preserve the component population as well as the individual obligations."""
    return {
        row["id"]: {
            "materials": sorted(item["part"] for item in row.get("materials", ())),
            "terms": operations["control_digests"].get(row["id"], []),
        }
        for row in operations["records"]
    }


def reconcile_orders(p, store, complete, data, gaps):
    root = "operations.json#"
    fields(
        data, "format revision scope cutoff complete transfers purchases production recoveries", root
    )
    if data["format"] != "operations/1" or data["scope"] != p.scope or data["cutoff"] != p.cutoff:
        raise InputError("operations.json requires operations/1 at the inventory scope and cutoff")
    if type(data["complete"]) is not bool:
        raise InputError("operations.json complete must be boolean")
    if not data["complete"]:
        gaps.append("operations.json is incomplete")
    revision = label(data["revision"], "operations revision")
    groups = (("transfers", transfer), ("purchases", purchase), ("production", production))
    count = sum(len(array(data[group], root + "/" + group)) for group, _ in groups)
    # IDs below must be unique and belong to the independent manifest. Otherwise
    # these expectations cannot establish exhaustive custody or uniqueness.
    documents_complete = data["complete"] and count == len(p.operations_ids) and bool(p.operations_ids)
    checks = Checks(p, store, complete, documents_complete, gaps)
    ids = set()
    work_orders = []
    if not p.operations_ids:
        gaps.append("Missing independent operations_ids in manifest.json")
    checks.proofs = recoveries(data["recoveries"])
    for group, handler in groups:
        for i, doc in enumerate(array(data[group], root + "/" + group)):
            path = f"{root}/{group}/{i}"
            if not isinstance(doc, dict):
                raise InputError(f"Expected a document at {path}")
            identity = label(doc.get("id"), path + "/id")
            if identity in ids:
                raise InputError(f"Duplicate operations document {identity!r}")
            if p.operations_ids and identity not in p.operations_ids:
                raise InputError(f"Unexpected operations document {identity!r}")
            ids.add(identity)
            checks.document = identity
            checks.refs = [path]
            pending = handler(checks, doc, path)
            if pending is not None:
                work_orders.append(pending)
    for job in work_orders:
        finish_production(checks, job)
    if checks.proofs:
        raise InputError("Recovery proof has no matching receipt through cutoff")
    missing = sorted(p.operations_ids - ids)
    if missing:
        gaps.append(f"Missing operations documents {missing}")
    if documents_complete and "observed" in complete:
        checks.check_balances()
    return {
        "revision": revision,
        "records": checks.records,
        "findings": checks.findings,
        **({"gaps": checks.gap_records} if checks.gap_records else {}),
        "scales": {part: rule.scale for part, rule in p.parts.items()},
        "control_digests": {document: sorted(terms) for document, terms in checks.controls.items()},
    }
