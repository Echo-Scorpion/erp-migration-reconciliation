"""Command line adapters. Valid business findings are always JSON on stdout."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from .batch import compare_exports, trace
from .bundle import capture, read_reviews, record_review, verify_bundle
from .evidence import explain
from .inventory import reconcile
from .validation import canonical, decode


def single(folder: Path) -> dict:
    return reconcile(decode((folder / "input.json").read_bytes())).to_dict()


def respond(action) -> int:
    try:
        result = action()
        if result is not None:
            sys.stdout.buffer.write(canonical(result))
        return 0
    except (ValueError, OSError, RecursionError, sqlite3.Error) as exc:
        print(f"Reconciliation failed. {exc}", file=sys.stderr)
        return 2


def check(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Compare the input.json in one directory.")
    parser.add_argument("packet", type=Path)
    args = parser.parse_args(argv)
    return respond(lambda: single(args.packet))


def _invoke(args):
    if args.command == "check":
        return single(args.packet)
    if args.command == "explain":
        return explain(decode((args.packet / "input.json").read_bytes()))
    if args.command == "compare":
        return compare_exports(args.folder, engine=args.engine, work=args.work)
    if args.command == "trace":
        for row in trace(args.folder, args.part, args.lot, args.location):
            sys.stdout.buffer.write(canonical(row))
        return None
    if args.command == "verify":
        return verify_bundle(args.folder, engine=args.engine, work=args.work, previous=args.previous)
    if args.command == "record":
        return record_review(
            args.folder,
            args.notes,
            issue=args.issue,
            owner=args.owner,
            reviewer=args.reviewer,
            reason=args.reason,
            decision=args.decision,
            retest=args.retest,
        )
    if args.command == "reviews":
        return read_reviews(args.folder, args.notes)
    return capture(
        args.folder,
        args.run,
        engine=args.engine,
        work=args.work,
        previous=args.previous,
        kind="nightly" if args.command == "nightly" else None,
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="erp-reconcile", description="Read-only inventory reconciliation"
    )
    actions = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("check", "Exact v1 decision"),
        ("explain", "v1 decision and source references"),
    ):
        sub = actions.add_parser(name, help=help_text)
        sub.add_argument("packet", type=Path)
    for command, description in [
        ("compare", "Calculate a stock export report"),
        ("capture", "Freeze a cutover or a linked retest"),
        ("nightly", "Reconcile at a later cutoff against a previous run"),
        ("verify", "Check bundle integrity and replay the evidence"),
    ]:
        sub = actions.add_parser(command, help=description)
        sub.add_argument(
            "folder",
            type=Path,
            help="Evidence bundle" if command == "verify" else "Dedicated input folder",
        )
        if command in {"capture", "nightly"}:
            sub.add_argument("run", type=Path, help="Separate destination for immutable evidence")
        if command != "compare":
            sub.add_argument(
                "--previous", type=Path, required=command == "nightly", help="Prior evidence bundle"
            )
        default = "reference" if command == "verify" else "sqlite"
        sub.add_argument(
            "--engine",
            choices=["sqlite", "reference"],
            default=default,
            help=f"Replay backend (default {default})",
        )
        sub.add_argument("--work", type=Path, help="Dedicated resumable SQLite checkpoint folder")
    sub = actions.add_parser("trace", help="Stream all contributions to one key as JSON Lines")
    for name in ("folder", "part", "lot", "location"):
        sub.add_argument(name, type=Path if name == "folder" else str)
    sub = actions.add_parser("record", help="Save a role's disposition outside a bundle")
    sub.add_argument("folder", type=Path)
    sub.add_argument("notes", type=Path)
    for key in ("issue", "owner", "reviewer", "reason", "decision"):
        sub.add_argument("--" + key, required=True)
    sub.add_argument("--retest", type=Path, help="Directly linked retest bundle")
    sub = actions.add_parser("reviews", help="Check review notes and list those for this run")
    sub.add_argument("folder", type=Path)
    sub.add_argument("notes", type=Path)
    args = parser.parse_args(argv)
    return respond(lambda: _invoke(args))
