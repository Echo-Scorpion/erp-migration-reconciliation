"""Strict, streaming export readers. File positions refer to the original physical CSV."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import Iterator

from .inventory import Movement
from .validation import InputError, array, decode, fields, instant, integer, label, part_id

ROLES = ("opening", "source", "target", "observed")
LEDGERS = ("source", "target")
REQUIRED = ("manifest.json", "opening.csv", "source.csv", "observed.csv")
FILES = (*REQUIRED, "target.csv", "authority.json", "operations.json")
JOURNAL = ("event", "part", "lot", "from", "to", "qty", "unit", "at")
ERP = ("document", "sku", "batch", "from_bin", "to_bin", "quantity", "uom", "posted_utc")
STOCK = ("part", "lot", "location", "ea")
MAX_TICKS = 2**63 - 1


def digest_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as f:
        for buf in iter(lambda: f.read(1024 * 1024), b""):
            h.update(buf)
    return h.hexdigest()


def source_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise InputError("Expected a directory containing manifest.json")
    files = []
    for p in sorted(folder.iterdir()):
        if p.is_symlink() or p.is_junction() or not p.is_file() or p.name not in FILES:
            raise InputError(f"Unexpected export {p.name!r}. Use a dedicated input folder")
        files.append(p)
    if not any(p.name == "manifest.json" for p in files):
        raise InputError("Missing manifest.json")
    return files


def fingerprint(folder: Path) -> dict[str, str]:
    return {p.name: digest_file(p) for p in source_files(folder)}


@lru_cache(maxsize=4096)
def _positive_ratio(text: str) -> Fraction:
    if not re.fullmatch(r"[0-9]{1,30}(?:\.[0-9]{1,18}|/[0-9]{1,30})?", text):
        raise InputError(f"Invalid exact conversion {text!r}")
    try:
        factor = Fraction(text)
    except ZeroDivisionError as exc:
        raise InputError("Unit conversion has a zero denominator") from exc
    if factor <= 0:
        raise InputError("Unit factors must be positive")
    return factor


def factors(data, where: str) -> dict[str, Fraction]:
    if not isinstance(data, dict) or not data:
        raise InputError(f"{where} needs approved unit factors")
    result = {}
    for unit, v in data.items():
        label(unit, where)
        if type(v) not in (str, int):
            raise InputError(f"{where}/{unit} expects an exact decimal or ratio")
        result[unit] = _positive_ratio(str(v))
    if "EA" in result and result["EA"] != 1:
        raise InputError(f"{where} EA must be one piece")
    return result


@lru_cache(maxsize=8192)
def _ticks(text: str, multiplier: int, denominator: int) -> int:
    if not re.fullmatch(r"-?[0-9]{1,30}(?:\.[0-9]{1,18})?", text):
        raise InputError(f"Expected an exact decimal, found {text!r}")
    whole, _, frac = text.partition(".")
    units, rem = divmod(int(whole + frac) * multiplier, denominator * 10 ** len(frac))
    if rem:
        raise InputError(f"Conversion of {text!r} loses precision at the declared scale")
    if abs(units) > MAX_TICKS:
        raise InputError("Quantity exceeds the exact signed storage range")
    return units


@dataclass(frozen=True, slots=True)
class Part:
    scale: int
    units: dict[str, Fraction]
    lots: frozenset[str]
    locations: frozenset[str]

    def ticks(self, text: str, unit: str | None = None) -> int:
        if unit is None:
            return _ticks(text, 10**self.scale, 1)
        if unit not in self.units:
            raise InputError(f"unknown_unit {unit!r}")
        f = self.units[unit]
        return _ticks(text, f.numerator * 10**self.scale, f.denominator)

    def display(self, ticks: int) -> str:
        a, b = divmod(abs(ticks), 10**self.scale)
        decimals = f".{b:0{self.scale}d}" if self.scale else ""
        return ("-" if ticks < 0 else "") + str(a) + decimals


@dataclass(frozen=True, slots=True)
class Profile:
    scope: str
    cutoff: str
    mapping_revision: str
    parts: dict[str, Part]
    files: dict
    authority: str | None
    checks: dict
    operations_required: bool
    operations_ids: frozenset[str]
    revisions: dict[str, dict[str, dict[str, Fraction]]]

    def factor(self, part, unit, revision=None):
        if revision is None or revision == self.authority:
            units = self.parts[part].units
        else:
            supplied = self.revisions.get(revision, {})
            if part not in supplied:
                raise InputError(f"Unapproved conversion revision {revision!r} for {part!r}")
            units = supplied[part]
        if unit not in units:
            raise InputError(f"unknown_unit {unit!r} for {part!r}")
        return units[unit]

    def convert(self, part, text, unit, revision=None):
        f = self.factor(part, unit, revision)
        return _ticks(text, f.numerator * 10 ** self.parts[part].scale, f.denominator)


def _names(values, where):
    names = array(values, where)
    distinct = frozenset(label(name, where) for name in names)
    if not names or len(names) != len(distinct):
        raise InputError(f"{where} requires a nonempty list of distinct identifiers")
    return distinct


def profile(folder: Path) -> Profile:
    m = decode((folder / "manifest.json").read_bytes())
    fields(
        m,
        "format scope cutoff mapping_revision parts files",
        "manifest.json",
        "operations_required operations_ids",
    )
    if m["format"] != "stock-exports/1":
        raise InputError("Unsupported export format. Expected stock-exports/1")
    scope = label(m["scope"], "scope")
    cutoff = instant(m["cutoff"], "cutoff")
    revision = label(m["mapping_revision"], "mapping_revision")
    if type(m.get("operations_required", False)) is not bool:
        raise InputError("operations_required must be boolean")
    if not isinstance(m["parts"], dict) or not m["parts"]:
        raise InputError("parts must declare every expected part")
    parts = {}
    for name, data in m["parts"].items():
        part_id(name, "part")
        fields(data, "scale units locations lots", name)
        scale = integer(data["scale"], name + "/scale", 0)
        if scale > 12:
            raise InputError("Scale exceeds 12 decimal places")
        parts[name] = Part(
            scale,
            factors(data["units"], name + "/units"),
            _names(data["lots"], name + "/lots"),
            _names(data["locations"], name + "/locations"),
        )
    files = fields(m["files"], " ".join(ROLES), "files")
    for role, meta in files.items():
        if role == "target" and meta is None:
            if (folder / "target.csv").exists():
                raise InputError("Undeclared target.csv present alongside a null target declaration")
            continue
        fields(meta, "rows complete", role, "maps sha256 cutoff export_id")
        if "export_id" in meta:
            label(meta["export_id"], role + "/export_id")
        integer(meta["rows"], role + "/rows", 0)
        if type(meta["complete"]) is not bool:
            raise InputError(f"{role} complete must be a boolean")
        if meta.get("cutoff", cutoff) != cutoff:
            raise InputError(f"{role} cutoff is not aligned to the packet")
        if "sha256" in meta and not re.fullmatch(r"[a-f0-9]{64}", label(meta["sha256"], "sha256")):
            raise InputError(f"{role} invalid SHA-256")
        maps = fields(meta.get("maps", {}), "", role + "/maps", "part lot location event unit")
        for key, mapping in maps.items():
            if not isinstance(mapping, dict):
                raise InputError(f"{role} {key} mapping requires an object")
            check = part_id if key == "part" else label
            for raw, resolved in mapping.items():
                check(raw, key)
                check(resolved, key)
            if len(set(mapping.values())) != len(mapping):
                raise InputError(f"{role} {key} mapping collapses distinct identifiers")
    auth = folder / "authority.json"
    authority = None
    checks = {}
    revisions = {}
    if auth.exists():
        spec = fields(
            decode(auth.read_bytes()), "revision units", "authority.json", "expected_close revisions"
        )
        authority = label(spec["revision"], "authority revision")
        if not isinstance(spec["units"], dict) or spec["units"].keys() != parts.keys():
            raise InputError("Independent unit authority and manifest scopes differ")
        for part, p in parts.items():
            if factors(spec["units"][part], part + "/authority") != p.units:
                raise InputError(f"Independent authority conflicts with conversion for {part}")
        versions = spec.get("revisions", {})
        if not isinstance(versions, dict):
            raise InputError("authority.json revisions must be a dictionary")
        for name, rules in versions.items():
            if label(name, "historical unit revision") == authority:
                raise InputError("Historical revision conflicts with current authority")
            if not isinstance(rules, dict) or not rules or rules.keys() - parts.keys():
                raise InputError(f"Invalid part scope for revision {name}")
            revisions[name] = {
                part: factors(value, f"authority.json/revisions/{name}/{part}")
                for part, value in rules.items()
            }
        checks = spec.get("expected_close", {})
        if not isinstance(checks, dict) or checks.keys() - parts.keys():
            raise InputError("Expected close includes undeclared parts")
        for part, rows in checks.items():
            for r in array(rows, "expected_close"):
                fields(r, "lot location ea", "expected_close")
                if (
                    label(r["lot"], "lot") not in parts[part].lots
                    or label(r["location"], "location") not in parts[part].locations
                ):
                    raise InputError("Independent control balance outside declared scope")
                parts[part].ticks(label(r["ea"], "ea"))
    ids = _names(m["operations_ids"], "operations_ids") if "operations_ids" in m else frozenset()
    return Profile(
        scope,
        cutoff,
        revision,
        parts,
        files,
        authority,
        checks,
        m.get("operations_required", False) or bool(ids),
        ids,
        revisions,
    )


@dataclass(frozen=True, slots=True)
class Balance:
    lot: str
    location: str
    ea: int
    ref: str

    @property
    def key(self):
        return self.lot, self.location


def _layout(header, role):
    if not header or len(set(header)) != len(header):
        raise InputError(f"{role}.csv requires unique nonblank headers")
    for names in (JOURNAL, ERP) if role in LEDGERS else (STOCK,):
        optional = {"note", "unit_revision"} if role in LEDGERS else {"note"}
        if set(header) - optional == set(names):
            return [header.index(col) for col in names]
    raise InputError(f"{role}.csv unsupported columns {header!r}")


def translate(maps: dict, key: str, value: str) -> str:
    if key in maps:
        if value not in maps[key]:
            raise InputError(f"Missing {key} mapping for {value!r}")
        return maps[key][value]
    return value


@dataclass(slots=True)
class ReadStats:
    read: int = 0
    ignored: int = 0
    transformed: int = 0

    def report(self, meta, *, stopped=False, rejected=0):
        return {
            "read": self.read + rejected,
            "included": self.read - self.ignored,
            "after_cutoff": self.ignored,
            "transformed": self.transformed,
            "stopped": stopped,
            "rejected": rejected,
            "export_id": meta.get("export_id"),
            "declared": meta["rows"],
            "declared_complete": meta["complete"],
        }


_UNDECODABLE = re.compile(r"[\udc80-\udcff]")


def _physical_lines(stream):
    """Defer UTF-8 errors to the actual line instead of a buffered read-ahead."""
    for line in stream:
        if not line.isascii() and _UNDECODABLE.search(line):
            raise UnicodeError("invalid UTF-8")
        yield line


def facts(
    folder: Path, p: Profile, role: str, *, stats: ReadStats | None = None, original: dict | None = None
) -> Iterator[tuple[int, str, Movement | Balance | None]]:
    """Count logical records, including excluded movements. Header is record 1."""
    maps = p.files[role].get("maps", {})
    stats = stats if stats is not None else ReadStats()
    skip = stats.read
    path = folder / (role + ".csv")
    with path.open(encoding="utf-8-sig", errors="surrogateescape", newline="") as stream:
        reader = csv.reader(_physical_lines(stream), strict=True)
        ref = path.name
        previous = 0
        try:
            header = next(reader, [])
            order = _layout(header, role)
            version = header.index("unit_revision") if "unit_revision" in header else None
            previous = reader.line_num
            for n, row in enumerate(reader, 2):
                start, end = previous + 1, reader.line_num
                previous = end
                if n <= skip + 1:
                    continue
                ref = f"{path.name}#record={n}&lines={start}"
                if end != start:
                    ref += f"-{end}"
                if len(row) != len(header):
                    raise InputError(f"row has {len(row)} columns, expected {len(header)}")
                values = [row[i] for i in order]
                if original is not None:
                    original.clear()
                    original.update(zip(header, row, strict=True))
                if role in LEDGERS:
                    event, part, lot, src, dst, qty, unit, at = values
                    instant(at, "at")
                    if at > p.cutoff:
                        stats.read += 1
                        stats.ignored += 1
                        yield n - 1, part, None
                        continue
                else:
                    part, lot, location, qty = values
                part = translate(maps, "part", part)
                lot = translate(maps, "lot", lot)
                if part not in p.parts:
                    raise InputError(f"Unmapped part {part!r}")
                rule = p.parts[part]
                if lot not in rule.lots:
                    raise InputError(f"Unmapped lot {lot!r} for {part!r}")
                if role in LEDGERS:
                    event = label(translate(maps, "event", event), "event")
                    src = translate(maps, "location", src) if src else None
                    dst = translate(maps, "location", dst) if dst else None
                    if not src and not dst:
                        raise InputError(f"{event} has no endpoint")
                    if (src and src not in rule.locations) or (dst and dst not in rule.locations):
                        raise InputError(f"{event} has an unmapped location {src!r} → {dst!r}")
                    mapped_unit = translate(maps, "unit", unit)
                    revision = (
                        label(row[version], "unit_revision") if version is not None else p.authority
                    )
                    ea = p.convert(part, qty, mapped_unit, revision)
                    if ea <= 0:
                        raise InputError(f"{event} requires a positive quantity")
                    if original is not None:
                        original_factor = str(p.factor(part, mapped_unit, revision))
                    item = Movement(at, event, lot, src, dst, ea, ref)
                    transformed = bool(
                        rule.scale
                        or mapped_unit != "EA"
                        or (
                            maps
                            and [event, part, lot, src or "", dst or "", qty, mapped_unit, at] != values
                        )
                    )
                else:
                    location = translate(maps, "location", location)
                    if location not in rule.locations:
                        raise InputError(f"Unmapped location {location!r} for {part!r}")
                    item = Balance(lot, location, rule.ticks(qty), ref)
                    transformed = bool(rule.scale or (maps and [part, lot, location, qty] != values))
                    original_factor = "1"
                if original is not None:
                    original["_factor"] = original_factor
                stats.read += 1
                stats.transformed += transformed
                yield n - 1, part, item
        except (UnicodeError, csv.Error) as exc:
            start = previous + 1
            end = max(start, reader.line_num + int(isinstance(exc, UnicodeError)))
            span = str(start) if end == start else f"{start}-{end}"
            ref = (
                f"{path.name}#record={stats.read + 2}&lines={span}"
                if previous
                else f"{path.name} header lines={span}"
            )
            raise InputError(f"{ref}: {exc}") from exc
        except InputError as exc:
            raise InputError(f"{ref}: {exc}") from exc
