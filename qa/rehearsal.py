"""Run the complete fictional rehearsal from a source tree or installed wheel."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from erp_reconcile import capture, compare_exports, read_reviews, record_review, trace, verify_bundle
from erp_reconcile.display import esc, shell

HERE = Path(__file__).resolve().parent
SAMPLES = HERE.parent / "samples"
RUNS = [
    ("01-cutover", "Wrong destination", "M2 directs six pieces to C. The grand total remains 24."),
    ("02-retest", "Journal corrected", "The transfer agrees. A stale closing export still shows C."),
    (
        "03-retest",
        "Closing export corrected",
        "The interrupted comparison resumed with the same findings as a fresh replay.",
    ),
    (
        "04-night",
        "Next cutoff",
        "One new transfer moves two pieces back to A. The prior close is reused.",
    ),
    (
        "05-late",
        "Backdated reversal",
        "A late inverse of that transfer changes the earlier period. Full replay restores A 18 and B 6.",
    ),
    (
        "06-workflow",
        "Two warehouses",
        "Inspect dispatch, split receipts, a lost reply, inspection stock, scrap and output genealogy.",
    ),
    (
        "07-unknown",
        "Missing history",
        "The same closing count with the target journal withheld leaves the receipt uncertain.",
    ),
]


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def read(folder, name):
    return json.loads((folder / name).read_bytes())


def write(folder, name, value):
    (folder / name).write_text(
        json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="",
    )


def _fixture(dest, *, corrected=False, night=0):
    """External fixture author. Never edits a prior run, source fixture or live system."""
    shutil.copytree(SAMPLES / "cutover", dest)
    # Simulate a new export supplied by the upstream owner.
    target = "sku,document,posted_utc,batch,from_bin,to_bin,quantity,uom\n0007,M2,2027-01-14T09:00:00Z,L1,A,B,006,EA\n"
    data = read(dest, "manifest.json")
    suffix = ""
    if night:
        target += "0007,M3,2027-01-15T08:00:00Z,L1,B,A,2,EA\n"
        suffix += "M3,0007,L1,B,A,2,EA,2027-01-15T08:00:00Z,return\n"
        if night == 2:
            target += "0007,M3-R,2027-01-15T09:00:00Z,L1,A,B,2,EA\n"
            suffix += "M3-R,0007,L1,A,B,2,EA,2027-01-15T09:00:00Z,late cancellation\n"
        data["cutoff"] = f"2027-01-{14 + night}T10:00:00Z"
        for side in ("source", "target"):
            data["files"][side]["rows"] += night
        with (dest / "source.csv").open("a", encoding="utf-8", newline="") as stream:
            stream.write(suffix)
        write(dest, "manifest.json", data)
    (dest / "target.csv").write_text(target, encoding="utf-8", newline="")
    if corrected:
        counts = "0007,L1,A,20\n0007,L1,B,4\n" if night == 1 else "0007,L1,A,18\n0007,L1,B,6\n"
        (dest / "observed.csv").write_text(
            "part,lot,location,ea\n" + counts, encoding="utf-8", newline=""
        )


def _restart(data, run, previous, root):
    checkpoint = root / "checkpoint"
    stages = []

    def stop(stage, key):
        if stage == "chunk" and key == "target/1":
            stages.append(key)
            raise InterruptedError("Simulated interruption after a durable target row")

    try:
        capture(data, run, previous=previous, work=checkpoint, progress=stop, chunk_size=1)
    except InterruptedError:
        require(stages == ["target/1"] and not run.exists(), "A partial result was exposed")
    else:
        raise AssertionError("Interruption not exercised")
    actual = capture(data, run, previous=previous, work=checkpoint, progress=stop, chunk_size=1)
    other = capture(data, root / "uninterrupted", previous=previous, engine="reference")
    require(actual == other, "Restart changed the evidence")
    return actual


def _display(run, root):
    command = [
        sys.executable,
        "-I",
        "-B",
        str(HERE / "receipt_reader.py"),
        str(run / "inputs" / "target.csv"),
        str(root / "projection.sqlite3"),
    ]
    result = [
        int(subprocess.check_output(command)),
        int(subprocess.check_output([*command, "--restart"])),
    ]
    require(result == [6, 6], "Interrupted receipt changed after reader restart")
    return result


def _show(out, proofs):
    body = [
        '<div class="kicker">Fictional exports · seven frozen runs</div><h1>From cutover to nightly review</h1>',
        "<p>Open any run to inspect the journals, balance exceptions and coverage. The external corrections and review notes are training examples. No operational decision is recorded.</p>",
    ]
    for i, ((name, title, note), proof) in enumerate(zip(RUNS, proofs, strict=True), 1):
        color = {"match": "good", "review": "warn", "incomplete": "unknown"}[proof["outcome"]]
        body.append(f"""<section class='card'><div class='space'>
        <h2><a href='{name}/review.html'>{i:02} · {esc(title)}</a></h2>
        <span class='{color}'>{esc(proof["outcome"].title())}</span></div>
        <p>{esc(note)}</p><code>{proof["run_id"][:16]}</code></section>""")
    body.append('<p><a href="summary.json">Run identities and checks</a></p>')
    (out / "index.html").write_text(
        shell("Reconciliation", "Offline rehearsal", "".join(body)), encoding="utf-8", newline=""
    )


def _execute(out, root):
    out.mkdir()
    one, two, three, four, five, six, seven = [out / name for name, _, _ in RUNS]
    notes = out / "notes"
    proofs = [capture(SAMPLES / "cutover", one)]
    packet = read(one, "report.json")["parts"][0]
    require(packet["decision"]["first_divergence"] == "M2", "Wrong first event")
    detail = list(trace(one / "inputs", "0007", "L1", "B"))
    require(
        len(detail) == 1
        and detail[0]["ref"] == "source.csv#record=2&lines=2-3"
        and detail[0]["signed_ea"] == 6,
        "Lost transfer evidence",
    )
    _fixture(root / "target-only")
    proofs.append(capture(root / "target-only", two, previous=one))
    stale = read(two, "report.json")["parts"][0]
    require(stale["first"] is None and len(stale["findings"]) == 2, "Stale close was misattributed")
    _fixture(root / "corrected", corrected=True)
    proofs.append(_restart(root / "corrected", three, two, root))
    for old, new, decision, reason in [
        (one, two, "request_correction", "Check destination against the dispatch ticket"),
        (two, three, "retested", "Compared a newly exported close at the original cutoff"),
    ]:
        note = record_review(
            old,
            notes,
            issue="F0001",
            owner="Exercise inventory",
            reviewer="Exercise control",
            decision=decision,
            reason=reason,
            retest=new,
        )
        require(read_reviews(old, notes) == [note], "Missing fictional disposition")
    for day, run, previous, method in [(1, four, three, "incremental"), (2, five, four, "full")]:
        fixture = root / f"day-{day}"
        _fixture(fixture, corrected=True, night=day)
        proofs.append(capture(fixture, run, previous=previous, kind="nightly"))
        require(read(run, "changes.json")["replay"][0]["method"] == method, "Wrong nightly strategy")
        require(
            compare_exports(fixture) == read(run, "report.json"), "Nightly/full replay disagreement"
        )
    proofs.append(capture(SAMPLES / "workflow", six))
    readback = _display(six, root)
    limited = root / "limited"
    shutil.copytree(SAMPLES / "workflow", limited, ignore=shutil.ignore_patterns("target.csv"))
    manifest = read(limited, "manifest.json")
    manifest["files"]["target"] = None
    write(limited, "manifest.json", manifest)
    proofs.append(capture(limited, seven))
    report = read(seven, "report.json")
    require(
        all(row["first"] is None and row["closing"]["replayed"] is None for row in report["parts"]),
        "Unknown replay asserted",
    )
    line = next(r for r in report["operations"]["records"] if r["id"] == "PO-2/1")
    require(
        line["receipts"][0]["resolution"] == "uncertain", "Receipt asserted without its target journal"
    )
    expected = ["review", "review", "match", "match", "match", "match", "incomplete"]
    for i, (name, _, _) in enumerate(RUNS):
        prior = out / RUNS[i - 1][0] if i in (1, 2, 3, 4) else None
        proof = verify_bundle(out / name, previous=prior)
        require(
            proof == proofs[i] and proof["outcome"] == expected[i], f"Verification failed for {name}"
        )
    summary = dict(
        decisions=expected,
        independent_replays=len(proofs),
        restart_equal=True,
        readback=readback,
        runs={row[0]: proof["run_id"] for row, proof in zip(RUNS, proofs, strict=True)},
    )
    write(out, "summary.json", summary)
    _show(out, proofs)
    return summary


def rehearse(destination):
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError("Select a new folder for this rehearsal")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".exercise-", dir=destination.parent) as scratch:
        root = Path(scratch)
        summary = _execute(root / "exercise", root)
        (root / "exercise").rename(destination)
        return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    print(json.dumps(rehearse(parser.parse_args().output), indent=2))
