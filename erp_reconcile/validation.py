"""Small, strict contract primitives shared by the offline readers."""

from __future__ import annotations

import json
import re
from datetime import datetime
from functools import lru_cache


class InputError(ValueError):
    """Input cannot safely be interpreted under the selected contract."""


def fields(value, keys: str, where: str, optional: str = "") -> dict:
    if not isinstance(value, dict):
        raise InputError(f"{where} must be an object")
    required = set(keys.split())
    missing = required - value.keys()
    extra = value.keys() - required - set(optional.split())
    if missing or extra:
        raise InputError(f"{where} missing {sorted(missing)}, unexpected {sorted(map(str, extra))}")
    return value


def array(value, where: str) -> list:
    if not isinstance(value, list):
        raise InputError(f"{where} must be an array")
    return value


def label(value, where: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value)
    ):
        raise InputError(f"{where} requires nonblank text without control characters")
    return value


def part_id(value, where: str) -> str:
    """Preserve embedded LF and CRLF in quoted part identifiers exactly."""
    if not isinstance(value, str):
        raise InputError(f"{where} requires a text part identifier")
    for line in value.replace("\r\n", "\n").split("\n"):
        label(line, where)
    return value


def integer(value, where: str, minimum: int | None = None) -> int:
    if type(value) is not int or (minimum is not None and value < minimum):
        limit = "" if minimum is None else f" >= {minimum}"
        raise InputError(f"{where} requires an integer{limit}")
    return value


@lru_cache(maxsize=4096)
def _valid_time(s: str) -> bool:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", s):
        return False
    try:
        datetime.fromisoformat(s)
    except ValueError:
        return False
    return True


def instant(value, where: str) -> str:
    if not isinstance(value, str) or not _valid_time(value):
        raise InputError(f"{where} requires a UTC second such as 2027-01-14T10:00:00Z")
    return value


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _invalid(value):
    raise InputError(f"unsupported numeric literal {value!r}, use integers or exact text")


def decode(data: bytes | str):
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    return json.loads(data, object_pairs_hook=_object, parse_constant=_invalid, parse_float=_invalid)


def canonical(value) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode("utf-8")
