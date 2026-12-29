"""Offline operator views. The machine record is canonical JSON."""

from __future__ import annotations

import csv
from collections import defaultdict, deque
from io import StringIO

from .display import amount, esc, shell, summary, table
from .exports import ROLES

COLUMNS = (
    "id",
    "kind",
    "document",
    "part",
    "event",
    "lot",
    "location",
    "expected",
    "replayed",
    "observed",
    "detail",
    "origins",
)
REVIEW_COLUMNS = ("owner_role", "reviewer_role", "reason", "decision", "retest_id")
FINDING_KEY = ("kind", "document", "part", "event", "lot", "location")


def _event(e, scale):
    if not e:
        return "No next event"
    return f"{e['event']} {e['at']} · {e['lot']} · {e['src'] or 'Outside'} → {e['dst'] or 'Outside'} · {amount(e['ea'], scale)} EA"


def _event_references(item, identity):
    lines = []
    for side in ("source", "target"):
        next_entry = item["first"][side]
        if next_entry:
            lines.append(f"{side} {next_entry['ref']}")
        ref = item["event_origins"][side]
        if ref and (not next_entry or ref != next_entry["ref"]):
            lines.append(f"{side} ID {identity} at {ref}")
    return " | ".join(lines)


def exceptions(report):
    """Address findings within a run. IDs are deliberately scoped to that run."""
    rows = []

    def append(kind, **kw):
        rows.append({"id": f"F{len(rows) + 1:04d}", "kind": kind, **kw})

    def controls(item, part, scale):
        view = item.get("control_view", "expected")
        for discrepancy in item["control_differences"] or []:
            info = [
                discrepancy["origin"],
                *(side + " " + ref for side in ROLES for ref in discrepancy["origins"][side] or []),
            ]
            against = {
                "expected": "source replay",
                "replayed": "target replay",
                "observed": "observed count",
            }[view]
            append(
                "independent control",
                part=part,
                lot=discrepancy["lot"],
                location=discrepancy["location"],
                expected=amount(discrepancy["authority_ea"], scale),
                replayed=amount(discrepancy["expected_ea"], scale) if view != "observed" else "Unknown",
                observed=amount(discrepancy["expected_ea"], scale) if view == "observed" else "—",
                detail="Control vs "
                + against
                + (". Use trace for all movements" if discrepancy["trace_required"] else ""),
                origins=" | ".join(info),
            )

    gaps = {r["index"]: r for r in report.get("operations", {}).get("gaps", [])}
    for i, issue in enumerate(report["issues"]):
        if i in gaps:
            append("evidence", **{k: v for k, v in gaps[i].items() if k != "index"})
        else:
            append("evidence", detail=issue)
    for item in report.get("available_checks", []):
        part = item["part"]
        scale = item["scale"]
        if item["first"]:
            a, b = item["first"]["source"], item["first"]["target"]
            origins = _event_references(item, item["first_divergence"])
            append(
                "journal",
                part=part,
                event=item["first_divergence"],
                expected=_event(a, scale),
                replayed=_event(b, scale),
                origins=origins,
                detail="First unequal entries in complete journals",
            )
        for finding in item["findings"]:
            info = [side + " " + ref for side in ROLES for ref in finding["origins"][side] or []]
            append(
                "balance",
                part=part,
                lot=finding["lot"],
                location=finding["location"],
                expected=amount(finding["expected_ea"], scale),
                replayed=amount(finding["replayed_ea"], scale),
                observed=amount(finding["observed_ea"], scale),
                detail="Partial comparison. Missing views are unknown."
                + (" Use trace for all movements." if finding["trace_required"] else ""),
                origins=" | ".join(info),
            )
        controls(item, part, scale)
    for item in report["parts"]:
        d = item["decision"]
        part = d["part"]
        scale = item["scale"]
        if item["first"]:
            a, b = item["first"]["source"], item["first"]["target"]
            origins = _event_references(item, d["first_divergence"])
            append(
                "journal",
                part=part,
                event=d["first_divergence"],
                expected=_event(a, scale),
                replayed=_event(b, scale),
                origins=origins,
                detail="First unequal entries in chronological order",
            )
        for finding in item["findings"]:
            info = [side + " " + row for side in ROLES for row in finding["origins"].get(side) or []]
            why = (
                "Observed count exported"
                if finding["basis"] == "exported"
                else "Absent from complete close, treated as zero"
            )
            if finding["trace_required"]:
                why += ". Use trace for the full list of contributing movements"
            append(
                "balance",
                part=part,
                lot=finding["lot"],
                location=finding["location"],
                expected=amount(finding["expected_ea"], scale),
                replayed=amount(finding["replayed_ea"], scale),
                observed=amount(finding["observed_ea"], scale),
                detail=why,
                origins=" | ".join(info),
            )
        controls(item, part, scale)
    for finding in report.get("operations", {}).get("findings", []):
        append(
            finding["code"],
            document=finding.get("document", ""),
            lot=finding.get("lot", ""),
            location=finding.get("location", ""),
            part=finding.get("part", ""),
            event=finding.get("event", ""),
            detail=finding["detail"],
            origins=" | ".join(finding["origins"]),
        )
    return rows


def compare_issues(older, report):
    """Describe visible changes without automatically closing prior findings."""

    def key(row):
        return tuple(row.get(k) for k in FINDING_KEY) + (
            row.get("detail") if row["kind"] == "evidence" else None,
        )

    def without_id(row):
        ignored = {"id"}
        if row["kind"] == "evidence" and row.get("document"):
            ignored.add("origins")
        return {k: v for k, v in row.items() if k not in ignored}

    def change(a, b, status):
        row = a or b
        return {
            "prior": a["id"] if a else None,
            "current": b["id"] if b else None,
            "comparison": status,
            **{k: row[k] for k in FINDING_KEY if k in row},
            **({"detail": row["detail"]} if row["kind"] == "evidence" and row.get("document") else {}),
        }

    now = exceptions(report)
    by_key = defaultdict(deque)
    for row in now:
        by_key[key(row)].append(row)
    comparisons = []
    paired = set()
    for prior in exceptions(older):
        choices = by_key[key(prior)]
        if choices:
            item = choices.popleft()
            paired.add(item["id"])
            status = "unchanged" if without_id(item) == without_id(prior) else "changed"
            comparisons.append(change(prior, item, status))
        else:
            comparisons.append(change(prior, None, "not_reported"))
    comparisons.extend(change(None, row, "new") for row in now if row["id"] not in paired)
    return comparisons


def csv_view(rows, *, worksheet=False):
    stream = StringIO(newline="")
    cols = COLUMNS + (REVIEW_COLUMNS if worksheet else ())
    writer = csv.DictWriter(stream, cols, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        # Delimit spreadsheet formulas in free text. JSON keeps exact text.
        writer.writerow(
            {
                k: ("'" + str(v) if str(v).lstrip().startswith(("=", "+", "-", "@")) else str(v))
                for k, v in row.items()
            }
        )
    return stream.getvalue().encode("utf-8")


CONTROLS = """
const input=document.getElementById('filter');
const cards=Array.from(document.querySelectorAll('.entry'));
function search(){
  let shown=0;
  for(const card of cards){
    card.hidden=!card.textContent.toLowerCase().includes(input.value.trim().toLowerCase());
    if(!card.hidden)shown++;
  }
  document.getElementById('visible').textContent=shown+' of '+cards.length+' sections';
}
input.addEventListener('input',search);
document.getElementById('reset').onclick=()=>{input.value='';search();input.focus()};
document.getElementById('expand').onclick=()=>{
  for(const c of cards)if(!c.hidden){
    c.open=true;
    c.querySelectorAll("details").forEach(child=>child.open=true);
  }
};
search();
"""


def _count(values, noun):
    return f"{len(values)} {noun}" + ("" if len(values) == 1 else "s")


def _part_card(item, rows, show, limited):
    d = item["decision"]
    part = d["part"]
    children = [r for r in rows if r.get("part") == part]
    cards = [
        f"""<details class="entry" {"open" if show else ""}><summary>
    Part {esc(part)} · {_count(children, "finding")} · {esc(item["coverage"].replace("_", " "))} history</summary>"""
    ]
    cards.append(summary(item, limited=limited))
    if item["control_differences"]:
        cards.append("<p class='warn'>The independent control differs from the source replay.</p>")
    if children:
        cards.append("<h3>Inspect source rows</h3>")
        for x in children:
            title = " · ".join(
                str(x[k]) for k in ("id", "kind", "document", "lot", "location", "event") if x.get(k)
            )
            cards.append(
                f"<section class='lite long'><b>{esc(title)}</b><br>{esc(x.get('detail', ''))}"
            )
            if x["kind"] == "independent control":
                cards.append(f"<br>Control {esc(x['expected'])} EA · Source {esc(x['replayed'])} EA")
            if x.get("origins"):
                cards.append(f"<br><code>{esc(x['origins'])}</code>")
            cards.append("</section>")
    else:
        cards.append("<p>No exceptions for this part within the available evidence.</p>")
    cards.append("</details>")
    return "".join(cards)


def _order_card(record, scales):
    name = record["id"]
    part = record["part"]
    scale = scales[part]
    content = [
        f"<details><summary>{esc(name)} · {esc(record['kind'].title())} · {esc(part)}</summary>",
        f"<p class='long'>{esc(record['summary'])}</p>",
    ]

    def metrics(item):
        s = scales[item["part"]]
        actual = item["observed"] or {}
        return table(
            ["Measure", "Expected EA", "Observed EA"],
            (
                (
                    "WIP" if key == "wip" else key.replace("_", " ").capitalize(),
                    amount(item["expected"][key], s),
                    amount(actual.get(key), s),
                )
                for key in sorted(item["expected"])
            ),
            f"Order quantities {name} · {item['part']}",
        )

    content.append(metrics(record))
    if record["kind"] == "purchase":
        content.append(
            table(
                ["Request", "Event", "Lot", "EA", "Unit revision", "Reply", "Evidence"],
                (
                    (
                        x["request"],
                        x["event"],
                        x["lot"],
                        amount(x["ea"], scale),
                        x["unit_revision"],
                        x["reply"],
                        x["resolution"].replace("_", " "),
                    )
                    for x in record["receipts"]
                ),
                "Receipt readback",
            )
        )
    if record["kind"] == "production":
        for material in record["materials"]:
            content.append(f"<h3 class='long'>{esc(material['part'])} · {esc(material['wip'])}</h3>")
            content.append(metrics(material))
        content.append("<h3>Finished lot genealogy</h3>")
        content.append(
            table(
                ["Lot", "Event", "Produced EA", "Input lots and issues"],
                (
                    (
                        output["lot"],
                        output["event"],
                        amount(output["ea"], scale),
                        " · ".join(
                            f"{x['part']} / {x['lot']} / {x['event']} / {amount(x['ea'], scales[x['part']])} EA"
                            for x in output["inputs"]
                        )
                        or "Missing",
                    )
                    for output in record["genealogy"]
                ),
                "Finished lot genealogy",
            )
        )
    content.append(
        f"<p class='long'>Document and journal origins<br><code>{esc(' | '.join(record['origins']))}</code></p></details>"
    )
    return "".join(content)


def viewer(report, run_id, hashes, changes, rows):
    result = report["outcome"]
    kind = {"review": "warn", "match": "good", "invalid": "warn", "incomplete": "unknown"}[result]
    caption = {
        "review": "Investigate differences",
        "incomplete": "Request missing evidence",
        "match": "The packet agrees",
        "invalid": "Correct the export",
    }[result]
    if result == "incomplete" and report["agreement"] == "different":
        caption = "Investigate differences and request missing evidence"
        kind = "warn"
    body = [
        f"""<div class="kicker long">{esc(report.get("scope", "Export"))} · {esc(report.get("cutoff", "Cutoff unavailable"))}</div>
    <div class="space"><h1>{caption}</h1><span class="{kind}">{esc(result.title())}</span></div>
    <p>Run <code>{run_id[:16]}</code> · {esc(report["coverage"].replace("_", " ").title())} evidence ·
    {_count(report.get("declared_parts", report["parts"]), "part")} · {_count(rows, "finding")}</p>
    <section class="card top"><h2>Review this run</h2>
    <p>Quantities are shown in base units. A packet only establishes agreement within its declared scope.
    A reviewer owns the decision to proceed.</p>"""
    ]
    for issue in report["issues"]:
        body.append(f"<p class='lite long'>{esc(issue)}</p>")
    if changes.get("previous"):
        changed = ", ".join(changes["changed_inputs"]) or "No input changes"
        body.append(f"""<details><summary>Compare previous run · {esc(changes["previous"][:16])}</summary>
            <p>{esc(changes["prior_outcome"])} → {esc(result)} · {changes["prior_findings"]} → {_count(rows, "finding")}</p>
            <p>Changed files · {esc(changed)}</p>""")
        if changes["findings"]:
            body.append(
                table(
                    ["Previous", "Current", "Finding", "Comparison"],
                    (
                        (
                            r["prior"] or "—",
                            r["current"] or "—",
                            " · ".join(r[k] for k in (*FINDING_KEY, "detail") if r.get(k)),
                            r["comparison"].replace("_", " "),
                        )
                        for r in changes["findings"]
                    ),
                    "Changes by finding",
                )
            )
            body.append(
                "<p>A finding can disappear when evidence is missing. Check coverage before recording a decision.</p>"
            )
        if "replay" in changes:
            body.append(f"<p>Previous cutoff · {esc(changes['previous_cutoff'])}</p>")
            body.append(
                table(
                    ["Part", "Replay", "Reason"],
                    (
                        (
                            r["part"],
                            r["method"],
                            ", ".join(r["reasons"]).replace("_", " ") or "Verified prefix",
                        )
                        for r in changes["replay"]
                    ),
                    "Replay strategy",
                )
            )
        body.append("</details>")
    body.append("""<div class="space"><a href="exceptions.csv" download>Exceptions CSV</a>
        <a href="worksheet.csv" download>Blank review worksheet</a>
        <a href="report.json">Machine report</a><a href="proof.json">Run manifest</a></div></section>""")
    body.append("""<div class="card controls space"><label>Find evidence
        <input type="search" id="filter" placeholder="Part, lot, event or file"></label>
        <span id="visible" aria-live="polite"></span>
        <button type="button" id="reset" class="secondary">Clear search</button>
        <button type="button" id="expand">Expand results</button></div>""")
    if "operations" in report:
        body.append(
            "<details class='entry' open><summary>Warehouse, purchasing and production checks</summary>"
        )
        for finding in report["operations"]["findings"]:
            title = " · ".join(filter(None, (finding.get("document"), finding["code"])))
            body.append(
                f"<p class='lite long'><b>{esc(title)}</b> · {esc(finding['detail'])}<br><code>{esc(' | '.join(finding['origins']))}</code></p>"
            )
        scales = report["operations"]["scales"]
        for line in report["operations"]["records"]:
            body.append(_order_card(line, scales))
        body.append("</details>")
    by_part = {}
    for r in rows:
        if "part" in r:
            by_part.setdefault(r["part"], []).append(r)
    ordered = sorted(report["parts"], key=lambda x: x["agreement"] != "different")
    for i, item in enumerate(ordered):
        body.append(
            _part_card(item, by_part.get(item["decision"]["part"], []), i == 0, result != "match")
        )
    for item in report.get("available_checks", []):
        part = item["part"]
        label = ", ".join(item["views"]) or "None"
        body.append(
            f"<details class='entry' open><summary>Part {esc(part)} · partial evidence</summary>"
        )
        body.append(f"<p>Comparable balance views · {esc(label)}. Other quantities are unknown.</p>")
        if item["history_compared"]:
            message = (
                "First unequal movement · " + item["first_divergence"]
                if item["first"]
                else "The two journals agree."
            )
        else:
            message = "History comparison unavailable. No supported event."
        body.append(f"<p>{esc(message)}</p>")
        related = [
            r
            for r in by_part.get(part, [])
            if r["kind"] in ("journal", "balance", "independent control")
        ]
        if related:
            body.append(
                table(
                    ["Finding", "Key", "Expected or control", "Compared replay", "Observed"],
                    (
                        (
                            r["id"],
                            r.get("event") or r["lot"] + " / " + r["location"],
                            r["expected"],
                            r["replayed"],
                            r.get("observed", "—"),
                        )
                        for r in related
                    ),
                    "Supported comparisons",
                )
            )
            for row in related:
                body.append(
                    f"<p class='long'>{row['id']} · {esc(row['detail'])}<br><code>{esc(row['origins'])}</code></p>"
                )
        body.append("</details>")
    body.append("<details class='entry'><summary>Frozen exports and coverage</summary>")
    body.append(
        f"<p class='long'>Mapping revision · {esc(report.get('mapping_revision', 'Unknown'))} · Unit authority · {esc(report.get('authority') or 'Unavailable')}</p>"
    )
    body.append(
        f"<p>Independent closing controls supplied for {len(report.get('independent_close', []))} of {len(report.get('declared_parts', []))} parts.</p>"
    )
    feeds = []
    for role in ROLES:
        c = report["counts"].get(role)
        if c:
            feeds.append(
                (
                    role,
                    c["export_id"] or "—",
                    c["declared"],
                    c["read"],
                    c["included"],
                    c["transformed"],
                    c["after_cutoff"],
                    c["rejected"],
                    "Stopped"
                    if c["stopped"]
                    else "Complete"
                    if c["declared_complete"] and c["read"] == c["declared"]
                    else "Partial",
                )
            )
        else:
            state = "Unavailable" if role in report["counts"] else "Unread"
            feeds.append((role, *["—"] * 7, state))
    body.append(
        table(
            [
                "Feed",
                "Export ID",
                "Declared",
                "Read",
                "Used",
                "Converted",
                "Later",
                "Rejected",
                "State",
            ],
            feeds,
            "Read counts",
        )
    )
    body.append(
        "<p>Converted rows are included in Used. Later rows fall after the cutoff. Counts stop at the first rejection.</p>"
    )
    for name, value in sorted(hashes.items()):
        body.append(
            f"<p class='long'><a href='inputs/{esc(name)}' download>{esc(name)}</a> · <code>{esc(value)}</code></p>"
        )
    body.append(
        "</details><p><small>Keep annotations outside this bundle. Only a new frozen export can change the calculated result.</small></p>"
    )
    return shell("Reconciliation", "Inventory evidence · offline", "".join(body), CONTROLS)
