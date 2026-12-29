"""Build only allowlisted files, then verify two isolated, offline installs."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import venv
from email.parser import BytesParser
from hashlib import sha256
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
LICENSE_FILES = {"LICENSE", "NOTICE"}
TOP = LICENSE_FILES | {
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "README.md",
    "SECURITY.md",
    "SPEC.md",
    "THIRD_PARTY.md",
    "verify.py",
    "app.py",
    "pyproject.toml",
    "requirements-dev.txt",
    "MANIFEST.in",
}
PATTERNS = (
    r"erp_reconcile/[a-z_0-9]+\.py",
    r"qa/(__init__|cases|conformance|heldout|limits|receipt_reader|rehearsal|release|scale|workload)\.py",
    r"tests/(__init__|test_(bundle|cli|contract|distribution|explain|exports|index|inventory|nightly|"
    r"operations|oracles|production|provenance|purchasing|rehearsal|scale))\.py",
    r"docs/(evidence|exports|operations|troubleshooting|verification)\.md",
    r"docs/wrong-bin\.png",
    r"examples/0[1-8]-[a-z-]+/input\.json",
    r"expected/0[1-8]-[a-z-]+\.json",
    r"samples/(cutover|workflow)/(manifest\.json|operations\.json|authority\.json|(source|target|opening|observed)\.csv)",
)


def require(check, message):
    if not check:
        raise ValueError(message)


def sources(root):
    files = set()
    lines = (root / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
    rules = (line for line in lines if line and not line.startswith("#"))
    require(next(rules, None) == "global-exclude *", "Disable automatic source discovery first")
    for line in rules:
        verb, _, name = line.partition(" ")
        require(
            verb == "include" and (name in TOP or any(re.fullmatch(p, name) for p in PATTERNS)),
            f"Unapproved release entry {line!r}",
        )
        require(name not in files, f"Repeated release path {name}")
        files.add(name)
    require(TOP <= files, "Incomplete release list")
    return sorted(files)


def _copy(src, dst, files):
    for name in files:
        p = src / name
        require(
            p.is_file() and p.resolve() == src.resolve() / name and not p.is_symlink(),
            f"Missing or linked release file {name}",
        )
        (dst / name).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(p, dst / name)


def _run(cwd, *argv):
    env = os.environ.copy()
    for key in ["PYTHONPATH", "PYTHONHOME", "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL"]:
        env.pop(key, None)
    env.update(
        PIP_NO_INDEX="1",
        PIP_DISABLE_PIP_VERSION_CHECK="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
        SOURCE_DATE_EPOCH="1704067200",
    )
    command = [str(s) for s in argv]
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True)
    if result.returncode:
        raise RuntimeError(
            f"{Path(command[0]).name} failed ({result.returncode})\n"
            + (result.stdout + result.stderr).decode("utf-8", "replace")[-3000:]
        )
    return result.stdout.decode("utf-8")


def _build(source, out, kind):
    print(f"Building local {kind}", file=sys.stderr, flush=True)
    out.mkdir(parents=True, exist_ok=True)
    code = f"from setuptools.build_meta import build_{kind} as build; import sys; build(sys.argv[1])"
    _run(source, sys.executable, "-B", "-c", code, out)
    ext = "*.whl" if kind == "wheel" else "*.tar.gz"
    (artifact,) = out.glob(ext)
    return artifact


def _extract(source, folder, files):
    with tarfile.open(source) as archive:
        names = set()
        parents = set()
        for m in archive.getmembers():
            path = PurePosixPath(m.name)
            require(
                not path.is_absolute()
                and ".." not in path.parts
                and "\\" not in m.name
                and (m.isfile() or m.isdir()),
                "Unsafe entry in local source archive",
            )
            parents.add(path.parts[0])
            if m.isfile():
                relative = PurePosixPath(*path.parts[1:]).as_posix()
                require(relative not in names, "Duplicate source entry")
                names.add(relative)
        require(len(parents) == 1, "Expected one source directory")
        extras = names - set(files) - {"PKG-INFO", "setup.cfg"}
        require(
            all(
                re.fullmatch(
                    r"erp_reconcile\.egg-info/(PKG-INFO|SOURCES\.txt|dependency_links\.txt|entry_points\.txt|top_level\.txt)",
                    s,
                )
                for s in extras
            ),
            "Unexpected source archive entries " + str(extras),
        )
        require(not set(files) - names, "Missing source files " + str(set(files) - names))
        archive.extractall(folder, filter="data")
    return folder / parents.pop()


def _verify_wheel(path, files):
    expected = {name for name in files if name.startswith("erp_reconcile/")}
    with ZipFile(path) as archive:
        names = set(archive.namelist())
        require(
            archive.testzip() is None and len(names) == len(archive.namelist()),
            "Damaged or repeated wheel entries",
        )
        require(not expected - names, "Package file missing from wheel")
        metadata = [
            name for name in names if re.fullmatch(r"erp_reconcile-[0-9.]+\.dist-info/METADATA", name)
        ]
        require(len(metadata) == 1, "Expected one wheel metadata file")
        info = metadata[0].removesuffix("METADATA")
        headers = BytesParser().parsebytes(archive.read(metadata[0]), headersonly=True)
        require(headers.get_all("License-Expression") == ["Apache-2.0"], "Wrong wheel license")
        require(
            set(headers.get_all("License-File", [])) == LICENSE_FILES, "Missing license declaration"
        )
        for name in LICENSE_FILES:
            member = f"{info}licenses/{name}"
            require(
                member in names and archive.read(member) == (ROOT / name).read_bytes(),
                f"Missing or altered wheel {name}",
            )
        allowed = {
            info + n for n in ("METADATA", "WHEEL", "entry_points.txt", "top_level.txt", "RECORD")
        }
        allowed.update(f"{info}licenses/{name}" for name in LICENSE_FILES)
        extras = names - expected - allowed
        require(not extras, f"Unapproved wheel entries {extras!r}")
        return {name: sha256(archive.read(name)).hexdigest() for name in expected}


def _consume(wheel, source, files, temp):
    print("Testing clean install and independent replay", file=sys.stderr, flush=True)
    consumer = temp / "clean consumer"
    venv_dir = temp / "clean environment"
    subset = [
        f
        for f in files
        if f.startswith(("examples/", "expected/", "samples/"))
        or f in {"app.py", "verify.py", "qa/rehearsal.py", "qa/receipt_reader.py"}
    ]
    _copy(source, consumer, subset)
    venv.EnvBuilder(with_pip=False).create(venv_dir)
    scripts = venv_dir / ("Scripts" if os.name == "nt" else "bin")
    exe = scripts / ("python.exe" if os.name == "nt" else "python")
    _run(
        consumer,
        sys.executable,
        "-B",
        "-m",
        "pip",
        "--python",
        exe,
        "install",
        "--no-cache-dir",
        "--no-index",
        "--no-deps",
        "--no-compile",
        wheel,
    )
    check = """
from pathlib import Path
import importlib.metadata,sys
import erp_reconcile
if not Path(erp_reconcile.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
    raise RuntimeError("Import escaped the clean environment")
if importlib.metadata.requires("erp-reconcile"):
    raise RuntimeError("Unexpected runtime dependency")
"""
    _run(consumer, exe, "-I", "-B", "-c", check)
    suffix = ".exe" if os.name == "nt" else ""
    cli = scripts / ("erp-reconcile" + suffix)
    legacy = scripts / ("erp-reconcile-v1" + suffix)
    result = _run(consumer, exe, "-I", "-B", "verify.py", "--run", legacy)
    require("8/8 implementation cases matched." in result, "No eight-packet acceptance record")
    expected = json.loads((consumer / "expected" / "01-wrong-bin.json").read_bytes())
    require(
        json.loads(_run(consumer, exe, "-I", "-B", "app.py", "examples/01-wrong-bin")) == expected,
        "Installed adapter differs",
    )
    exercise = consumer / "rehearsal"
    summary = json.loads(_run(consumer, exe, "-I", "-B", "qa/rehearsal.py", exercise))
    proof = json.loads(
        _run(
            consumer,
            cli,
            "verify",
            exercise / "05-late",
            "--previous",
            exercise / "04-night",
            "--engine",
            "sqlite",
        )
    )
    require(proof["run_id"] == summary["runs"]["05-late"], "Installed replay changed")
    return summary, exercise


def release(output, exercise=None):
    output = output.resolve()
    require(not output.exists(), "Use a fresh distribution directory")
    if exercise is not None:
        exercise = exercise.resolve()
        require(
            not exercise.exists()
            and not exercise.is_relative_to(output)
            and not output.is_relative_to(exercise),
            "Use separate fresh distribution and exercise directories",
        )
    files = sources(ROOT)
    with TemporaryDirectory(prefix="offline build ") as directory:
        root = Path(directory).resolve()
        src = root / "source"
        _copy(ROOT, src, files)
        bundles = root / "distributions"
        source = _build(src, bundles, "sdist")
        wheel = _build(src, bundles, "wheel")
        extracted = _extract(source, root / "unpacked", files)
        for name in files:
            require(
                (extracted / name).read_bytes() == (src / name).read_bytes(),
                f"Source archive changed {name}",
            )
        rebuilt = _build(extracted, root / "rebuild", "wheel")
        original = _verify_wheel(wheel, files)
        require(original == _verify_wheel(rebuilt, files), "Wheel and rebuilt source runtime differ")
        require(
            all(
                sha256((src / name).read_bytes()).hexdigest() == digest
                for name, digest in original.items()
            ),
            "Packaged runtime differs from the selected files",
        )
        first, from_wheel = _consume(wheel, src, files, root / "wheel install")
        second, _ = _consume(rebuilt, extracted, files, root / "sdist install")
        require(first == second, "Rehearsals across installation formats differ")
        sums = {file.name: sha256(file.read_bytes()).hexdigest() for file in [wheel, source]}
        (bundles / "SHA256SUMS").write_text(
            "".join(f"{value}  {name}\n" for name, value in sorted(sums.items())),
            encoding="ascii",
            newline="",
        )
        if exercise is not None:
            shutil.copytree(from_wheel, exercise)
        shutil.copytree(bundles, output)
        return dict(
            distributions=sums,
            allowlisted_files=len(files),
            clean_installs=2,
            exact_cases_each=8,
            rehearsal=first,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--exercise", type=Path)
    args = parser.parse_args()
    print(json.dumps(release(args.output, args.exercise), indent=2))
