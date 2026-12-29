"""Measure a frozen cutover, including durable staging, rendering and integrity checks."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sqlite3
import subprocess
import sys
import time
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from .limits import restrict
from .workload import generate, require, validate


class Interruption(Exception):
    pass


def _size(root):
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


def _worker(inputs, output, engine, count, parts, lots, chunk, stop, priority):
    from erp_reconcile import capture

    limits, peak = restrict(priority)
    loaded = _revision()
    db = output.parent / "checkpoint" if engine == "sqlite" else None
    started = time.perf_counter()
    cpu = time.process_time()
    points = {}

    def observe(stage, key):
        role, _, position = key.partition("/")
        if stage == "chunk" and role == "source":
            points.setdefault("first_source_commit", int(position))
            if stop and int(position) >= count // 2:
                points["interrupted_at"] = int(position)
                raise Interruption
        if stage == "loaded":
            points["through_" + role + "_s"] = round(time.perf_counter() - started, 3)
        if stage == "partition":
            points.setdefault("first_partition_s", round(time.perf_counter() - started, 3))
            points["last_partition_s"] = round(time.perf_counter() - started, 3)

    proof = None
    try:
        proof = capture(inputs, output, engine=engine, work=db, progress=observe, chunk_size=chunk)
    except Interruption:
        require(stop and not output.exists(), "Unexpected partial evidence")
    elapsed = time.perf_counter() - started
    result = dict(
        engine=engine,
        limits=limits,
        source_digest=loaded,
        seconds=round(elapsed, 4),
        cpu_seconds=round(time.process_time() - cpu, 4),
        phases=points,
        **peak(),
        checkpoint_bytes=_size(db) if db else 0,
    )
    if stop:
        require(proof is None, "No checkpoint interruption occurred")
        result["interrupted"] = True
    else:
        require(proof is not None, "No complete report")
        report = json.loads((output / "report.json").read_bytes())
        result.update(
            report_digest=proof["report_digest"],
            run_id=proof["run_id"],
            verified_faults=validate(report, count, parts, lots),
            bundle_bytes=_size(output),
        )
    return result


def _invoke(root, trial, engine, opts, stop=False):
    cmd = [
        sys.executable,
        "-B",
        "-m",
        "qa.scale",
        "--worker",
        str(root / "input"),
        str(trial / "evidence"),
        "--rows",
        str(opts.rows),
        "--parts",
        str(opts.parts),
        "--lots",
        str(opts.lots),
        "--engine",
        engine,
        "--chunk",
        str(opts.chunk),
        "--priority",
        opts.priority,
    ]
    if stop:
        cmd.append("--stop")
    start = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, cwd=root / "runtime")
    if proc.returncode:
        raise RuntimeError(
            proc.stderr.decode("utf-8", errors="replace") or f"Worker failed, exit {proc.returncode}"
        )
    result = json.loads(proc.stdout)
    require(result["source_digest"] == opts.expected_revision, "Runtime changed during the measurement")
    result["launch_through_validation_s"] = round(time.perf_counter() - start, 4)
    return result


def _revision():
    from erp_reconcile import __file__ as module

    digest = sha256()
    for source in sorted(Path(module).parent.glob("*.py")):
        digest.update(source.name.encode())
        digest.update(source.read_text(encoding="utf-8").encode())
    return digest.hexdigest()


def benchmark(opts):
    root = Path("work")
    root.mkdir(exist_ok=True)
    details = dict(
        workload="pair-transfers/1",
        rows_per_side=opts.rows,
        parts=opts.parts,
        lots=opts.lots,
        chunk_size=opts.chunk,
        python=platform.python_version(),
        platform=platform.system(),
        machine=platform.machine(),
        sqlite=sqlite3.sqlite_version,
        source_digest=_revision(),
    )
    # Reserve headroom for indexes, temporary pages, a frozen copy and concurrent work.
    if shutil.disk_usage(root).free < opts.rows * 1600 + 200 * 1024**2:
        raise RuntimeError("Insufficient disk headroom for the requested fixture")
    engines = ["reference", "sqlite"] if opts.engine == "both" else [opts.engine]
    runs = []
    identifiers = set()
    with TemporaryDirectory(prefix="scale ", dir=root) as tmp:
        folder = Path(tmp).resolve()
        opts.expected_revision = details["source_digest"]
        # Freeze code before measuring. All repeats use the same isolated copy.
        import erp_reconcile

        for name, path in (
            ("qa", Path(__file__).parent),
            ("erp_reconcile", Path(erp_reconcile.__file__).parent),
        ):
            target = folder / "runtime" / name
            target.mkdir(parents=True)
            for file in path.glob("*.py"):
                if name == "erp_reconcile" or file.name in (
                    "__init__.py",
                    "scale.py",
                    "workload.py",
                    "limits.py",
                ):
                    shutil.copyfile(file, target / file.name)
        start = time.perf_counter()
        generate(folder / "input", opts.rows, opts.parts, opts.lots)
        details.update(
            generate_seconds=round(time.perf_counter() - start, 4), input_bytes=_size(folder / "input")
        )
        for n in range(opts.repeat):
            for engine in engines if n % 2 == 0 else reversed(engines):
                with TemporaryDirectory(prefix="run ", dir=folder) as trial:
                    item = _invoke(folder, Path(trial), engine, opts)
                    identifiers.add(item["run_id"])
                    runs.append(item)
                    print(
                        f"{engine} {n + 1}: {item['seconds']} s, peak RSS {item['peak_rss_bytes']} bytes",
                        file=sys.stderr,
                        flush=True,
                    )
        if opts.interrupt:
            with TemporaryDirectory(prefix="restart ", dir=folder) as trial:
                first = _invoke(folder, Path(trial), "sqlite", opts, True)
                second = _invoke(folder, Path(trial), "sqlite", opts)
                at = first["phases"]["interrupted_at"]
                require(
                    second["phases"].get("first_source_commit", opts.rows) > at,
                    "Repeated a committed chunk",
                )
                identifiers.add(second["run_id"])
                details.update(interrupted=first, resumed=second)
    require(len(identifiers) == 1, "Canonical report or evidence changed between runs")
    stats = {}
    for engine in engines:
        values = [r for r in runs if r["engine"] == engine]
        times = [r["seconds"] for r in values]
        memory = max(max(v["peak_rss_bytes"], v.get("peak_private_bytes", 0)) for v in values)
        stats[engine] = dict(
            seconds=times,
            median_s=median(times),
            range_s=[min(times), max(times)],
            peak_bytes=memory,
            within_time_memory=(max(times) <= 600 and memory <= 2_000_000_000)
            if opts.rows == 1_000_000
            else None,
        )
    return {
        **details,
        "identical_evidence": True if len(runs) > 1 or opts.interrupt else None,
        "runs": runs,
        "summary": stats,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=10000)
    parser.add_argument("--parts", type=int, default=32)
    parser.add_argument("--lots", type=int, default=4)
    parser.add_argument("--chunk", type=int, default=25000)
    parser.add_argument("--engine", choices=["reference", "sqlite", "both"], default="sqlite")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument(
        "--priority",
        choices=["background", "inherit"],
        default="background",
        help="Yield CPU by default or inherit the caller's scheduling priority",
    )
    parser.add_argument("--interrupt", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", nargs=2, type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--stop", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.chunk <= 0 or args.repeat <= 0:
        parser.error("Choose positive batch and repeat counts")
    if args.interrupt and (args.chunk >= args.rows or args.engine == "reference"):
        parser.error("For restart include SQLite and choose a chunk smaller than the input")
    if args.worker:
        print(
            json.dumps(
                _worker(
                    *args.worker,
                    args.engine,
                    args.rows,
                    args.parts,
                    args.lots,
                    args.chunk,
                    args.stop,
                    args.priority,
                )
            )
        )
        return
    if args.output and args.output.exists():
        parser.error("Use a new output file to keep the previous measurement")
    value = benchmark(args)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8", newline="") as file:
            file.write(json.dumps(value, indent=2, sort_keys=True) + "\n")
    print(json.dumps(value["summary"] if args.output else value, sort_keys=True))


if __name__ == "__main__":
    main()
