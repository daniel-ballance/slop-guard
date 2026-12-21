"""Read versioned adapter tables from the scanner package only."""

import tomllib
from pathlib import Path

type Args = tuple[str, ...]


def packaged(name: str) -> str:
    return Path(__file__).with_name(name + ".toml").read_text(encoding="utf-8")


def catalogue(text: str, capability: str) -> dict[str, dict]:
    data = tomllib.loads(text)
    version = data.pop("version", None)
    if (
        type(version) is not int
        or version != 1
        or data.pop("capability", None) != capability
        or set(data) != {"python", "ts"}
        or not all(isinstance(group, dict) and group for group in data.values())
    ):
        msg = f"Expected a version 1 {capability} catalogue with python and ts sections."
        raise ValueError(msg)
    return data


def fields(raw: object, *, strings: set[str], arrays: set[str], required: set[str]) -> dict:
    if not isinstance(raw, dict) or raw.keys() - strings - arrays or required - raw.keys():
        optional = (strings | arrays) - required
        msg = f"Expected {sorted(required)} and optional fields from {sorted(optional)}."
        raise ValueError(msg)
    result = {}
    for key, value in raw.items():
        if key in strings and isinstance(value, str) and value.strip():
            result[key] = value
        elif (
            key in arrays
            and isinstance(value, list)
            and value
            and all(isinstance(v, str) and v.strip() for v in value)
        ):
            result[key] = tuple(value)
        else:
            msg = f"Invalid adapter field {key!r}"
            raise ValueError(msg)
    return result
