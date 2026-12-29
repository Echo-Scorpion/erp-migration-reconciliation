"""Track each component in its own unit. Link issues to individual output lots."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

from .exports import _positive_ratio
from .inventory import Movement
from .validation import InputError, array, fields, label, part_id


@dataclass(slots=True)
class WorkOrder:
    """A ticket with registered postings, awaiting cross-document allocation checks."""

    doc: dict
    path: str
    refs: list[str]
    planned: int
    materials: list[dict]
    rates: dict[str, tuple[Fraction, str]]
    consumption: dict[tuple[str, str], Movement | None]
    outputs: list[tuple[str, dict, Movement | None]]


def _material(c, doc, path, consumption):
    fields(doc, "part per_output wip staged consumed scrap observed", path)
    part = doc["part"]
    wip = c.location(part, doc["wip"])
    rate = _positive_ratio(label(doc["per_output"], path + "/per_output"))
    c.retain("material", part, wip, str(rate))
    expected = {"staged": 0, "consumed": 0, "scrap": 0}
    entries = []
    for kind in expected:
        for i, row in enumerate(array(doc[kind], path + "/" + kind)):
            origin = f"{path}/{kind}/{i}"
            keys = "event at lot ea" + (" location" if kind != "consumed" else "")
            fields(row, keys, origin)
            if kind == "staged":
                src, dst = c.location(part, row["location"]), wip
            elif kind == "scrap":
                src, dst = wip, c.location(part, row["location"])
            else:
                src, dst = wip, None
            leg = c.leg(row, part, row["lot"], src, dst, origin)
            if kind == "consumed":
                # A scheduled issue has a known identity and date but no current quantity.
                consumption[part, row["event"]] = leg
            if leg is not None:
                expected[kind] += leg.ea
                entries.append((leg, kind))
    available = defaultdict(int)
    for leg, kind in sorted(entries, key=lambda x: x[0].order):
        available[leg.lot] += leg.ea if kind == "staged" else -leg.ea
        if available[leg.lot] < 0:
            c.finding(
                "negative_wip",
                part,
                f"{leg.event} uses more of lot {leg.lot} than was staged.",
                [leg.ref, *c.refs],
                leg.event,
            )
    for lot in sorted(c.rule(part).lots):
        c.dedicated_balance("wip", part, lot, wip, available.get(lot, 0))
    expected["wip"] = sum(available.values())
    observed = c.compare(part, expected, doc["observed"], path + "/observed")
    return dict(part=part, wip=wip, expected=expected, observed=observed, per_output=str(rate)), rate


def _assignable(needs, issues):
    """Can whole, earlier issue quantities fill all known shortfalls?

    Each state is a vector of remaining needs in base-unit ticks. One step
    either leaves the issue unassigned or credits it to just one output.
    Return None if the search is expensive. Missing links stay gaps either way.
    """
    if not needs:
        return True
    if any(ticks.denominator != 1 for _, ticks in needs):
        return False
    initial = tuple(int(ticks) for _, ticks in needs)
    largest = max(initial)
    latest = max(deadline for deadline, _ in needs)
    choices = sorted(((at, qty) for at, qty in issues if at < latest and qty <= largest), reverse=True)
    available = sum(qty for _, qty in choices)
    if available < sum(initial):
        return False
    states = {initial}
    budget = 65_536
    for order, amount in choices:
        # Each attempted allocation may copy an entire vector.
        budget -= len(states) * len(needs) ** 2
        if budget < 0:
            return None
        available -= amount
        previous, states = states, set()
        for state in previous:
            # Skip this issue only when the rest could still cover the demand.
            if sum(state) <= available:
                states.add(state)
            seen = set()
            for i, (deadline, _) in enumerate(needs):
                # Process latest issues first. Any remaining issue can serve every
                # currently eligible output, so equal residuals are interchangeable.
                if order < deadline and amount <= state[i] and state[i] not in seen:
                    seen.add(state[i])
                    after = (*state[:i], state[i] - amount, *state[i + 1 :])
                    if not any(after):
                        return True
                    states.add(after)
        if not states:
            return False
    return False


def _other_posting(c, key, here, origin, event, wip, output):
    """Report conflicting facts. Only another explicit ticket rules out this issue."""
    part, issue = key
    postings = [
        (side, found) for side in c.ledgers if (found := c.store.event(part, side, issue)) is not None
    ]
    c.refs.extend(found.ref for _, found in postings)
    if key in c.claims:
        c.finding(
            "incompatible_input",
            part,
            f"{event} cites {issue}, which is not a consumption issue for {c.document}.",
            [here, c.claims[key], origin, *(found.ref for _, found in postings)],
            event,
        )
        return True
    observed = False
    for side, found in postings:
        if found.src != wip or found.dst is not None:
            c.finding(
                side + "_input",
                part,
                f"{event} cites {issue}. {side.title()} shows {found.src or 'Outside'} → "
                f"{found.dst or 'Outside'} instead of consumption from {wip}.",
                [here, origin, found.ref],
                event,
            )
        elif output is not None and found.order >= output.order:
            c.finding(
                side + "_input",
                part,
                f"{event} does not follow {issue} as posted in the {side} journal.",
                [here, origin, found.ref],
                event,
            )
        else:
            observed = True
    if output is None and observed:
        c.gap(part, f"Missing consumption ticket for posted issue {issue}", here, event)
    return False


def _outputs(c, job):
    doc, consumption, rates = job.doc, job.consumption, job.rates
    product = doc["output_part"]
    locations = {m["part"]: m["wip"] for m in job.materials}
    # With no links at all, a zero allocation is not a measured zero. Only bound
    # possible allocations when the declared ticket population is complete and
    # an independent observation confirms the whole issued quantity.
    confirmed = {
        m["part"]: f"{job.path}/materials/{i}/observed/consumed"
        for i, m in enumerate(job.materials)
        if c.documents_complete
        and m["observed"] is not None
        and m["observed"]["consumed"] == m["expected"]["consumed"]
    }
    used = set()
    links = []
    pending = []
    for origin, row, output in job.outputs:
        inputs = []
        amounts = defaultdict(int)
        unresolved = set()
        missing = set()
        for j, item in enumerate(array(row["inputs"], origin + "/inputs")):
            here = f"{origin}/inputs/{j}"
            fields(item, "event part", here)
            part = part_id(item["part"], here + "/part")
            key = part, label(item["event"], here + "/event")
            if part not in rates:
                raise InputError(f"{here} requires a part on the bill of materials, got {part!r}")
            # An allocation claims a part/event even when the issue record is absent.
            # Its identity is shared across all orders in this export.
            if key in c.allocations:
                raise InputError(
                    f"{here} input {key!r} already allocated to output at {c.allocations[key]}"
                )
            c.allocations[key] = here
            if output is None:
                c.retain("scheduled_allocation", product, row["event"], item)
            else:
                c.retain("allocation", output.event, part, key[1])
            if key not in consumption and _other_posting(
                c, key, here, origin, row["event"], locations[part], output
            ):
                continue
            leg = consumption.get(key)
            if output is None:
                if leg is not None:
                    used.add(key)
                    c.gap(
                        part,
                        f"Output for consumed {part} event {key[1]} is scheduled after cutoff",
                        here,
                        key[1],
                    )
                continue
            if leg is None:
                missing.add(part)
                c.gap(part, f"Missing production genealogy for {key!r}", here, output.event)
                if key in consumption:
                    c.finding(
                        "output_before_consumption",
                        product,
                        f"{output.event} precedes scheduled issue {key[1]}.",
                        [c.claims[key], here, origin, *c.refs],
                        output.event,
                    )
                else:
                    unresolved.add(part)
                continue
            used.add(key)
            if leg.order >= output.order:
                c.finding(
                    "output_before_consumption",
                    product,
                    f"{output.event} does not follow {leg.event}.",
                    [leg.ref, origin, *c.refs],
                    output.event,
                )
            amounts[part] += leg.ea
            inputs.append(
                {"part": part, "event": leg.event, "lot": leg.lot, "ea": leg.ea, "origin": leg.ref}
            )
        if output is None:
            continue
        for part, (rate, spec) in rates.items():
            if part not in amounts:
                if part not in missing:
                    c.gap(part, f"Missing input genealogy for {part}", origin, output.event)
                if part not in confirmed:
                    continue
            wanted = Fraction(output.ea, 10 ** c.rule(product).scale) * rate
            actual = Fraction(amounts[part], 10 ** c.rule(part).scale)
            # Untraced inputs leave a possible shortfall open. A known excess
            # remains a contradiction even with additional components missing.
            if actual > wanted or (actual < wanted and part not in unresolved):
                pending.append((part, spec, output, wanted, actual, part in unresolved))
        links.append(
            {
                "event": output.event,
                "lot": output.lot,
                "ea": output.ea,
                "origin": origin,
                "inputs": inputs,
            }
        )
    unassigned = defaultdict(list)
    for part, event in sorted(consumption.keys() - used):
        if consumption[part, event] is None:
            continue
        unassigned[part].append(consumption[part, event])
        c.gap(
            part,
            f"Missing output genealogy for consumed {part} event {event}",
            consumption[part, event].ref,
            event,
        )
    _check_quantities(c, doc["bom_revision"], pending, unassigned, confirmed)
    return links


def _check_quantities(c, revision, pending, unassigned, confirmed):
    """Check direct evidence first, then joint feasibility for each component."""
    deferred = defaultdict(list)
    for part, spec, output, wanted, actual, partial in pending:
        # Do not infer a shortage when an earlier unassigned issue could supply it.
        earlier = [leg for leg in unassigned[part] if leg.order < output.order]
        possible = Fraction(sum(leg.ea for leg in earlier), 10 ** c.rule(part).scale)
        if actual < wanted <= actual + possible:
            deferred[part].append((output, spec, wanted - actual, possible, len(earlier)))
            continue
        qualifier = "at least " if partial else ""
        detail = f"{revision} calls for {wanted} EA of {part} for {output.event}. Allocated {qualifier}{actual} EA."
        if possible and actual < wanted:
            detail += f" Another {possible} EA remains unallocated."
        pool = [confirmed[part]] if not actual and part in confirmed else []
        c.finding(
            "bom_consumption",
            part,
            detail,
            [spec, output.ref, *pool, *(leg.ref for leg in earlier), *c.refs],
            output.event,
        )
    # Each output can look feasible on its own. For every chronological prefix,
    # count the eligible issues once. A failed bound identifies the work order,
    # without asserting which individual output received too little.
    for part, needs in sorted(deferred.items()):
        needed = Fraction()
        refs = []
        deadlines = []
        pool = [confirmed[part]] if part in confirmed else []
        for output, spec, gap, possible, count in sorted(needs, key=lambda item: item[0].order):
            needed += gap
            refs.append(output.ref)
            deadlines.append((output.order, gap * 10 ** c.rule(part).scale))
            if needed > possible or len(refs) > count:
                detail = (
                    f"{len(refs)} outputs require another {needed} EA of {part}. "
                    f"At most {possible} EA is available from {count} earlier unallocated "
                    f"{'issue' if count == 1 else 'issues'}. Each issue can supply only one output."
                )
                sources = [leg.ref for leg in unassigned[part] if leg.order < output.order]
                c.finding("bom_consumption", part, detail, [spec, *refs, *pool, *sources, *c.refs])
                break
        else:
            issues = unassigned[part]
            if _assignable(deadlines, ((leg.order, leg.ea) for leg in issues)) is False:
                detail = (
                    f"No allocation of whole, earlier {part} issues can supply the remaining "
                    f"{needed} EA at the required quantities for {', '.join(n[0].event for n in needs)}."
                )
                c.finding(
                    "bom_consumption",
                    part,
                    detail,
                    [spec, *refs, *pool, *(leg.ref for leg in issues), *c.refs],
                )


def production(c, doc, path) -> WorkOrder:
    fields(doc, "id output_part planned_ea bom_revision materials outputs observed", path)
    part = doc["output_part"]
    planned = c.amount(part, doc["planned_ea"], path + "/planned_ea")
    revision = label(doc["bom_revision"], path + "/bom_revision")
    c.retain("production", part, c.quantity(part, planned), revision)
    consumption = {}
    rates = {}
    components = []
    for i, row in enumerate(array(doc["materials"], path + "/materials")):
        origin = f"{path}/materials/{i}"
        material, rate = _material(c, row, origin, consumption)
        if material["part"] in rates:
            raise InputError(f"{path} requires one material rule for each component")
        rates[material["part"]] = rate, origin + "/per_output"
        components.append(material)
    if not components:
        raise InputError(f"{path} requires an explicit bill of materials")
    outputs = []
    for i, row in enumerate(array(doc["outputs"], path + "/outputs")):
        origin = f"{path}/outputs/{i}"
        fields(row, "event at lot location ea inputs", origin)
        output = c.leg(row, part, row["lot"], None, c.location(part, row["location"]), origin)
        outputs.append((origin, row, output))
    return WorkOrder(doc, path, c.refs, planned, components, rates, consumption, outputs)


def finish_production(c, job: WorkOrder):
    """Resolve inputs only after every order has declared its own posting identities."""
    doc, planned, components = job.doc, job.planned, job.materials
    part, revision = doc["output_part"], doc["bom_revision"]
    c.document, c.refs = doc["id"], job.refs
    links = _outputs(c, job)
    made = sum(x["ea"] for x in links)
    if made > planned:
        c.finding("overproduction", part, "Finished units exceed the stated order quantity.", c.refs)
    expected = dict(produced=made, remaining=max(0, planned - made))
    observed = c.compare(part, expected, doc["observed"], job.path + "/observed")
    display = c.rule(part).display
    summary = [f"{revision} · {part} · {display(made)} of {display(planned)} produced"]
    for item in components:
        x = item["expected"]
        show = c.rule(item["part"]).display
        summary.append(
            f"{item['part']} · {show(x['consumed'])} consumed · {show(x['scrap'])} scrap · {show(x['wip'])} in progress"
        )
    c.record(
        doc,
        "production",
        ". ".join(summary),
        part=part,
        planned=planned,
        bom_revision=revision,
        materials=components,
        expected=expected,
        observed=observed,
        genealogy=links,
    )
