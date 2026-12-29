"""Receipt quantities, availability and recovery evidence at a shared cutoff."""

from __future__ import annotations

from .validation import InputError, array, fields, instant, integer, label


def recoveries(rows):
    by_request = {}
    for i, row in enumerate(array(rows, "recoveries")):
        path = f"operations.json#/recoveries/{i}"
        fields(row, "request event revision commits before_restart after_restart", path)
        key = label(row["request"], path + "/request")
        if key in by_request:
            raise InputError(f"Duplicate recovery evidence for request {key!r}")
        label(row["revision"], path + "/revision")
        label(row["event"], path + "/event")
        if row["commits"] is not None:
            integer(row["commits"], path + "/commits", 0)
        by_request[key] = row, path
    return by_request


def _resolve(c, part, leg, request, reply, path, valid):
    """A returned response and a durably observed receipt are different facts."""
    proof = c.proofs.pop(request, None)
    if proof is None:
        if reply == "received":
            return "acknowledged"
        c.gap(
            part,
            f"Missing recovery evidence for request {request}. Verify the original receipt",
            path,
            leg.event,
        )
        return "uncertain"
    row, ref = proof
    c.refs.append(ref)
    before = len(c.findings)
    gaps = len(c.gaps)
    if row["event"] != leg.event:
        c.finding(
            "receipt_identity",
            part,
            f"{request} refers to {row['event']} instead of {leg.event}.",
            [ref, path],
            leg.event,
        )
        # Readbacks and commit counts for a different event say nothing about this one.
        return "conflict"
    if row["commits"] is None:
        c.gap(part, f"Unknown commit count for request {request}", ref + "/commits", leg.event)
    elif row["commits"] != 1:
        c.finding(
            "commit_count",
            part,
            f"{request} expected one durable effect, observed {row['commits']}.",
            [ref + "/commits", path],
            leg.event,
        )
    for view in ("before_restart", "after_restart"):
        if row[view] is None:
            c.gap(part, f"Missing readback for request {request} ({view})", ref + "/" + view, leg.event)
            continue
        rule = c.rule(part)
        got = rule.ticks(label(row[view], ref + "/" + view))
        if got != leg.ea:
            c.finding(
                view,
                part,
                f"{request} {view.replace('_', ' ')} expected {rule.display(leg.ea)} EA, observed {rule.display(got)} EA.",
                [ref + "/" + view, path, *c.refs],
                leg.event,
            )
    if len(c.findings) != before or not valid:
        return "conflict"
    if len(c.gaps) > gaps or not c.can_confirm_receipt:
        return "uncertain"
    return "observed_once"


def _quantity(c, part, row, version, path):
    return c.profile.convert(
        part, label(row["qty"], path + "/qty"), label(row["unit"], path + "/unit"), version
    )


def _receipts(c, part, rows, path):
    tickets = {}
    balances = {}
    for i, row in enumerate(array(rows, path)):
        origin = f"{path}/{i}"
        fields(row, "request event lot at location qty unit unit_revision condition reply", origin)
        request = label(row["request"], origin + "/request")
        if request in c.requests:
            raise InputError(f"Reused receipt request {request!r} at {origin}")
        c.requests.add(request)
        if row["reply"] not in ("lost", "received") or row["condition"] not in (
            "accepted",
            "quarantine",
            "rejected",
        ):
            raise InputError(f"Invalid receipt reply or condition at {origin}")
        at = instant(row["at"], origin + "/at")
        if at > c.profile.cutoff:
            c.future_event(part, label(row["event"], origin + "/event"), at, origin, row)
            continue
        version = label(row["unit_revision"], origin + "/unit_revision")
        qty = _quantity(c, part, row, version, origin)
        dest = c.location(part, row["location"])
        before = len(c.findings)
        leg = c.leg(row, part, row["lot"], None, dest, origin, quantity=qty)
        if leg is None:
            continue
        c.retain("receipt", leg.event, request, version, row["condition"], row["reply"])
        resolution = _resolve(c, part, leg, request, row["reply"], origin, len(c.findings) == before)
        tickets[leg.event] = {
            "event": leg.event,
            "at": leg.at,
            "request": request,
            "lot": leg.lot,
            "ea": leg.ea,
            "unit_revision": version,
            "condition": row["condition"],
            "reply": row["reply"],
            "resolution": resolution,
            "origin": origin,
            "changes": [],
        }
        balances[leg.event, dest] = (row["condition"], leg.ea)
    return tickets, balances


def _changes(c, part, rows, path, tickets, balances):
    queue = []
    for i, row in enumerate(array(rows, path)):
        origin = f"{path}/{i}"
        fields(row, "event at receipt action from to qty unit", origin)
        at = instant(row["at"], origin + "/at")
        event = label(row["event"], origin + "/event")
        if at <= c.profile.cutoff:
            queue.append((at, event, i, row, origin))
        else:
            c.future_event(part, event, at, origin, row)
    returned = 0
    for at, event, _, row, origin in sorted(queue):
        receipt = label(row["receipt"], origin + "/receipt")
        ticket = tickets.get(receipt)
        c.retain("change", event, receipt, row["action"])
        if not ticket or (ticket["at"], receipt) >= (at, event):
            raise InputError(f"{origin} requires its earlier receipt {receipt!r}")
        version = ticket["unit_revision"]
        qty = _quantity(c, part, row, version, origin)
        src = c.location(part, row["from"])
        dst = row["to"]
        action = row["action"]
        state, available = balances.get((receipt, src), (None, 0))
        if qty <= 0 or qty > available:
            raise InputError(f"{origin} exceeds the original receipt balance at {src}")
        if action == "return":
            if dst is not None:
                raise InputError(f"{origin} requires an external return destination")
            returned += qty
        elif action in ("release", "reject") and state == "quarantine":
            dst = c.location(part, dst)
            condition = "accepted" if action == "release" else "rejected"
            current, n = balances.get((receipt, dst), (condition, 0))
            if current != condition and n:
                raise InputError(f"Conflicting inspection states at {origin}")
            balances[receipt, dst] = (condition, n + qty)
        else:
            raise InputError(f"Invalid inspection transition at {origin}")
        balances[receipt, src] = (state, available - qty)
        c.leg(row, part, ticket["lot"], src, dst, origin, quantity=qty)
        ticket["changes"].append(
            dict(event=event, at=at, action=action, ea=qty, unit_revision=version, origin=origin)
        )
    return returned


def purchase(c, doc, path):
    fields(doc, "id part ordered_ea returns_reopen receipts changes observed", path)
    part = doc["part"]
    ordered = c.amount(part, doc["ordered_ea"], path + "/ordered_ea")
    if type(doc["returns_reopen"]) is not bool:
        raise InputError(f"{path} must explicitly state whether returns reopen the order")
    c.retain("purchase", part, c.quantity(part, ordered), doc["returns_reopen"])
    tickets, balances = _receipts(c, part, doc["receipts"], path + "/receipts")
    returned = _changes(c, part, doc["changes"], path + "/changes", tickets, balances)
    received = sum(row["ea"] for row in tickets.values())
    expected = dict(received=received, accepted=0, quarantine=0, rejected=0)
    for condition, n in balances.values():
        expected[condition] += n
    remaining = ordered - received + (returned if doc["returns_reopen"] else 0)
    # A later return cannot retroactively authorize an earlier over-receipt.
    timeline = [(t["at"], t["event"], t["ea"], t["origin"]) for t in tickets.values()]
    if doc["returns_reopen"]:
        timeline.extend(
            (x["at"], x["event"], -x["ea"], x["origin"])
            for t in tickets.values()
            for x in t["changes"]
            if x["action"] == "return"
        )
    capacity = ordered
    for _, event, change, origin in sorted(timeline):
        capacity -= change
        if change > 0 and capacity < 0:
            c.finding(
                "over_receipt",
                part,
                f"{event} exceeded the authorized order quantity at receipt by {c.rule(part).display(-capacity)} EA.",
                [origin, *c.refs],
                event,
            )
    expected.update(returned=returned, outstanding=max(0, remaining))
    observed = c.compare(part, expected, doc["observed"], path + "/observed")
    show = c.rule(part).display
    lost = [
        f"{t['request']} · {t['resolution'].replace('_', ' ')}"
        for t in tickets.values()
        if t["reply"] == "lost"
    ]
    summary = (
        f"{show(received)} received · {show(expected['accepted'])} accepted · "
        f"{show(expected['quarantine'])} in quarantine · {show(expected['rejected'])} rejected · "
        f"{show(returned)} returned · {show(expected['outstanding'])} outstanding"
    )
    if lost:
        summary += ". Lost reply · " + ", ".join(lost) + ". Verify before any retry."
    c.record(
        doc,
        "purchase",
        summary,
        part=part,
        ordered=ordered,
        undelivered=max(0, ordered - received),
        expected=expected,
        observed=observed,
        receipts=list(tickets.values()),
    )
