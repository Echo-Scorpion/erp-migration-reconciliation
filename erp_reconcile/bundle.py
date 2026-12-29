"""Portable evidence packages with separate append-only reviewer records."""

from __future__ import annotations

import shutil
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .batch import _calculate, compare_exports
from .exports import digest_file, fingerprint
from .nightly import prepare
from .operations import order_controls
from .report import compare_issues, csv_view, exceptions, viewer
from .validation import InputError, canonical, decode, fields, label

VERSION = "evidence/1"
ARTIFACTS = ("report.json", "changes.json", "exceptions.csv", "worksheet.csv", "review.html")
DISPOSITIONS = {"investigate", "request_export", "request_correction", "retested", "defer"}


def _hash(value: bytes):
    return sha256(value).hexdigest()


def _separate(a: Path, b: Path):
    left, right = a.resolve(), b.resolve()
    if left.is_relative_to(right) or right.is_relative_to(left):
        raise InputError("Inputs, evidence, checkpoints and notes need separate directories")


def _render(report, hashes, changes):
    rows = exceptions(report)
    data = {
        "report.json": canonical(report),
        "changes.json": canonical(changes),
        "exceptions.csv": csv_view(rows),
        "worksheet.csv": csv_view(rows, worksheet=True),
    }
    identity = {
        "format": VERSION,
        "files": hashes,
        "previous": changes["previous"],
        "kind": changes["kind"],
        "outcome": report["outcome"],
        "report_digest": _hash(data["report.json"]),
        "changes_digest": _hash(data["changes.json"]),
    }
    run_id = _hash(canonical(identity))
    data["review.html"] = viewer(report, run_id, hashes, changes, rows).encode("utf-8")
    proof = {**identity, "run_id": run_id, "artifacts": {k: _hash(v) for k, v in data.items()}}
    return data, proof


def _read_bundle(root: Path):
    try:
        if root.is_symlink() or root.is_junction() or not root.is_dir():
            raise InputError("Expected an unlinked evidence folder")
        expected = {"proof.json", "inputs", *ARTIFACTS}
        if {p.name for p in root.iterdir()} != expected:
            raise InputError("Unexpected or missing evidence files")
        for p in root.iterdir():
            if p.is_symlink() or p.is_junction() or (p.name != "inputs" and not p.is_file()):
                raise InputError(f"Unsafe evidence file {p.name!r}")
        data = (root / "proof.json").read_bytes()
        proof = fields(
            decode(data),
            "format files previous kind outcome report_digest changes_digest run_id artifacts",
            "proof",
        )
        if proof["format"] != VERSION or data != canonical(proof):
            raise InputError("Unrecognized or changed evidence manifest")
        if fingerprint(root / "inputs") != proof["files"]:
            raise InputError("Frozen input fingerprint mismatch")
        if not isinstance(proof["artifacts"], dict) or set(proof["artifacts"]) != set(ARTIFACTS):
            raise InputError("Invalid artifact manifest")
        for name in ARTIFACTS:
            if digest_file(root / name) != proof["artifacts"][name]:
                raise InputError(f"Evidence digest mismatch for {name}")
        report = decode((root / "report.json").read_bytes())
        changes = decode((root / "changes.json").read_bytes())
        if _render(report, proof["files"], changes)[1] != proof:
            raise InputError("Evidence manifest and regenerated artifacts disagree")
        return proof, report, changes
    except (KeyError, TypeError, AttributeError, OSError) as exc:
        raise InputError(f"Malformed evidence bundle: {exc}") from exc


def _order_scope(report):
    if "operations" in report:
        return order_controls(report["operations"])
    return report.get("retained_orders", {})


def _change_set(hashes, report, prior, kind, plan=None):
    if prior is None:
        return {"kind": kind, "previous": None, "changed_inputs": []}
    parent, older, _ = prior
    if not older.get("scope") or older.get("scope") != report.get("scope"):
        raise InputError("Previous run must describe the same scope")
    before, after = set(older["declared_parts"]), set(report["declared_parts"])
    if before - after or (kind == "retest" and before != after):
        raise InputError("Previous part scope must be preserved")
    if older["operations_required"] and not report["operations_required"]:
        raise InputError("Previous operations scope must be preserved")
    if kind == "retest":
        if set(older["operations_ids"]) != set(report["operations_ids"]):
            raise InputError("Retest order scope must be preserved")
        if older["dimensions"] != report["dimensions"]:
            raise InputError("Retest lot and location scope must be preserved")
        if "operations.json" in parent["files"] and not (
            "operations" in older or "retained_orders" in older
        ):
            raise InputError("Previous order controls could not be verified. Start a new baseline.")
        earlier, later = _order_scope(older), _order_scope(report)
        if not older["operations_ids"] and earlier.keys() != later.keys():
            raise InputError("Retest order scope must be preserved")
        for document, original in sorted(earlier.items()):
            current = later.get(document, {})
            if original["materials"] and original["materials"] != current.get("materials"):
                raise InputError(
                    f"Retest would change the bill of materials for {document!r}. "
                    "Use a new baseline for revised components."
                )
            if set(original["terms"]).difference(current.get("terms", ())):
                raise InputError(
                    f"Retest would change or remove an independent order control for {document!r}. "
                    "Preserve the original terms and legs or start a new baseline."
                )
        for part, control in older["control_digests"].items():
            if report["control_digests"].get(part) != control:
                raise InputError(
                    "Retests must preserve independent control quantities. Use a new baseline for revised controls"
                )
    if set(older["independent_close"]) - set(report["independent_close"]):
        raise InputError("Independent closing controls cannot be removed from a linked run")
    if kind == "retest" and older.get("cutoff") != report.get("cutoff"):
        raise InputError("Retests must use the original cutoff")
    if kind == "nightly" and older.get("cutoff", "") >= report.get("cutoff", ""):
        raise InputError("Nightly cutoff must advance")
    changed = [
        k
        for k in sorted(hashes.keys() | parent["files"].keys())
        if hashes.get(k) != parent["files"].get(k)
    ]
    changes = {
        "kind": kind,
        "previous": parent["run_id"],
        "prior_outcome": older["outcome"],
        "prior_findings": len(exceptions(older)),
        "changed_inputs": changed,
        "findings": compare_issues(older, report),
    }
    if kind == "nightly":
        changes.update(previous_cutoff=older["cutoff"], replay=plan.rows if report["parts"] else [])
    return changes


def _plan(kind, prior, previous, folder):
    if kind != "nightly":
        return None
    parent = Path(previous) / "inputs"
    plan = prepare(parent, prior[1], folder)
    if fingerprint(parent) != prior[0]["files"]:
        raise InputError("Previous inputs changed while building nightly replay")
    return plan


def capture(
    folder: Path | str,
    destination: Path | str,
    *,
    previous=None,
    engine="sqlite",
    work=None,
    progress=None,
    chunk_size=50000,
    kind=None,
) -> dict:
    """Freeze before calculating. An identical retry reuses a verified package."""
    folder, destination = Path(folder), Path(destination)
    _separate(folder, destination)
    if work is not None:
        _separate(folder, Path(work))
        _separate(destination, Path(work))
    kind = kind or ("retest" if previous else "cutover")
    if (kind == "cutover") != (previous is None) or kind not in ("retest", "cutover", "nightly"):
        raise InputError("Use a previous run for retest or nightly comparisons only")
    if previous is not None:
        _separate(Path(previous), destination)
        if work is not None:
            _separate(Path(previous), Path(work))
    prior = _read_bundle(Path(previous)) if previous is not None else None
    hashes = fingerprint(folder)
    if destination.exists():
        proof, old, changes = _read_bundle(destination)
        plan = _plan(kind, prior, previous, destination / "inputs")
        if hashes != proof["files"] or _change_set(hashes, old, prior, kind, plan) != changes:
            raise InputError("Existing evidence differs. Choose a fresh destination")
        return proof
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".freeze-", dir=destination.parent) as scratch:
        stage = Path(scratch) / "bundle"
        inputs = stage / "inputs"
        inputs.mkdir(parents=True)
        for name in hashes:
            shutil.copyfile(folder / name, inputs / name)
        if hashes != fingerprint(inputs) or hashes != fingerprint(folder):
            raise InputError("Input changed during freeze. Retry from a consistent export")
        plan = _plan(kind, prior, previous, inputs)
        report = _calculate(
            inputs, engine, work, progress, chunk_size, plan, prior[0]["run_id"] if plan else None
        )
        changes = _change_set(hashes, report, prior, kind, plan)
        data, proof = _render(report, hashes, changes)
        for name, content in data.items():
            (stage / name).write_bytes(content)
        (stage / "proof.json").write_bytes(canonical(proof))
        _read_bundle(stage)
        if destination.exists():
            raise InputError("Another run created the destination")
        stage.rename(destination)
    return proof


def verify_bundle(root: Path | str, *, engine="reference", previous=None, work=None) -> dict:
    """Check the artifacts and recalculate using the selected independent backend."""
    root = Path(root)
    proof, stored, changes = _read_bundle(root)
    if work is not None:
        _separate(root, Path(work))
    if previous is not None:
        if proof["kind"] == "cutover":
            raise InputError("A cutover has no predecessor")
        if work is not None:
            _separate(Path(previous), Path(work))
        prior = _read_bundle(Path(previous))
        plan = _plan(proof["kind"], prior, previous, root / "inputs")
        if _change_set(proof["files"], stored, prior, proof["kind"], plan) != changes:
            raise InputError("Wrong predecessor or altered retest history")
    fresh = compare_exports(root / "inputs", engine=engine, work=work)
    if canonical(fresh) != canonical(stored):
        raise InputError("Replayed findings differ from the stored report")
    return proof


def record_review(
    root: Path | str,
    directory: Path | str,
    *,
    issue: str,
    owner: str,
    reviewer: str,
    decision: str,
    reason: str,
    retest=None,
) -> dict:
    """Record a role's disposition only. There is no action or approval channel."""
    root, directory = Path(root), Path(directory)
    _separate(root, directory)
    proof, report, _ = _read_bundle(root)
    if issue not in {r["id"] for r in exceptions(report)}:
        raise InputError("Unknown issue identifier for this run")
    if decision not in DISPOSITIONS:
        raise InputError("Select investigate, request_export, request_correction, retested or defer")
    later = None
    if retest is not None:
        _separate(directory, Path(retest))
        second, child, changes = _read_bundle(Path(retest))
        if (
            second["kind"] != "retest"
            or _change_set(second["files"], child, (proof, report, None), "retest") != changes
        ):
            raise InputError("Retest must link directly to the reviewed run")
        later = second["run_id"]
    elif decision == "retested":
        raise InputError("Retested decisions require the linked retest bundle")
    note = dict(
        format="review/1",
        run_id=proof["run_id"],
        issue=issue,
        owner_role=label(owner, "owner role"),
        reviewer_role=label(reviewer, "reviewer role"),
        decision=decision,
        reason=label(reason, "reason"),
        retest_id=later,
    )
    body = canonical(note)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (_hash(body) + ".json")
    try:
        with path.open("xb") as f:
            f.write(body)
    except FileExistsError:
        if path.is_symlink() or path.read_bytes() != body:
            raise InputError("Existing review record differs")
    return note


def read_reviews(root: Path | str, directory: Path | str) -> list[dict]:
    """Read the checked notes addressed to this exact run, in stable digest order."""
    root, directory = Path(root), Path(directory)
    _separate(root, directory)
    proof, report, _ = _read_bundle(root)
    issues = {row["id"] for row in exceptions(report)}
    result = []
    for path in sorted(directory.iterdir()):
        if path.is_symlink() or not path.is_file() or path.suffix != ".json":
            raise InputError("Unexpected entry in review directory")
        body = path.read_bytes()
        if _hash(body) != path.stem:
            raise InputError("Review record digest mismatch")
        note = fields(
            decode(body),
            "format run_id issue owner_role reviewer_role decision reason retest_id",
            "review",
        )
        if note["format"] != "review/1" or canonical(note) != body:
            raise InputError("Malformed review")
        if note["run_id"] != proof["run_id"]:
            continue
        for key in ("issue", "decision", "reason", "owner_role", "reviewer_role"):
            label(note[key], key)
        if note["issue"] not in issues or note["decision"] not in DISPOSITIONS:
            raise InputError("Unknown review disposition or issue")
        if note["decision"] == "retested" and not note["retest_id"]:
            raise InputError("Missing linked retest ID")
        result.append(note)
    return result
