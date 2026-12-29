"""Only allowlisted project sources, examples and public guides ship."""

import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from qa.release import _verify_wheel, sources

ROOT = Path(__file__).resolve().parents[1]


class DistributionTests(unittest.TestCase):
    def test_explicit_release_list(self):
        names = sources(ROOT)
        for name in names:
            self.assertTrue((ROOT / name).is_file(), name)
        self.assertTrue({"LICENSE", "NOTICE", "examples/01-wrong-bin/input.json"} <= set(names))
        for path in (ROOT / "erp_reconcile").glob("*.py"):
            self.assertIn(path.relative_to(ROOT).as_posix(), names)

    def test_private_inputs_and_globs_rejected(self):
        manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            for bad in [
                "include ../private.csv",
                "include work/example.csv",
                "include .env",
                "recursive-include samples *.csv",
                "include tests/*.py",
                "include docs/internal/notes.md",
                "include qa/local_notes.py",
                "include tests/test_private.py",
                "include README.md",
            ]:
                (folder / "MANIFEST.in").write_text(f"{manifest}\n{bad}\n", encoding="utf-8")
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    sources(folder)

    def test_license_and_notice_must_match_the_project(self):
        info = "erp_reconcile-0.1.3.dist-info"
        metadata = "License-Expression: Apache-2.0\nLicense-File: LICENSE\nLicense-File: NOTICE\n"
        files = ["erp_reconcile/__init__.py", "LICENSE", "NOTICE"]

        def wheel(omit=None, replace=None):
            stream = BytesIO()
            with ZipFile(stream, "w") as archive:
                archive.writestr(files[0], b"")
                archive.writestr(f"{info}/METADATA", metadata if replace != "METADATA" else "")
                for name in files[1:]:
                    if name != omit:
                        content = b"changed" if name == replace else (ROOT / name).read_bytes()
                        archive.writestr(f"{info}/licenses/{name}", content)
            return stream

        self.assertIn(files[0], _verify_wheel(wheel(), files))
        for name in files[1:]:
            with self.subTest(missing=name), self.assertRaises(ValueError):
                _verify_wheel(wheel(omit=name), files)
        for name in [*files[1:], "METADATA"]:
            with self.subTest(changed=name), self.assertRaises(ValueError):
                _verify_wheel(wheel(replace=name), files)
