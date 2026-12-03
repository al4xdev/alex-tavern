"""Recursive JSON type and the single admission point for untrusted decoded JSON.

json.loads returns an untyped value; everything else in the harness works on
`Json` after `admit` has walked it, so no untyped value crosses into the tools.
"""

from __future__ import annotations

import json
from pathlib import Path

type Json = None | bool | int | float | str | list[Json] | dict[str, Json]
type JsonObject = dict[str, Json]


def admit(value: object) -> Json:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, list):
        return [admit(item) for item in value]
    if isinstance(value, dict):
        admitted: dict[str, Json] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"non-string JSON key {key!r}")
            admitted[key] = admit(item)
        return admitted
    raise ValueError(f"not a JSON value: {type(value).__name__}")


def loads(text: str | bytes) -> Json:
    decoded: object = json.loads(text)
    return admit(decoded)


def load_object(path: Path) -> JsonObject:
    value = loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def read_jsonl(path: Path) -> list[JsonObject]:
    rows: list[JsonObject] = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = loads(line)
        if not isinstance(row, dict):
            raise ValueError(f"{path}: JSONL row is not an object")
        rows.append(row)
    return rows


def dumps(value: Json, *, indent: int | None = None) -> str:
    return json.dumps(value, ensure_ascii=False, indent=indent, sort_keys=False)


def get_object(value: Json, key: str) -> JsonObject | None:
    if isinstance(value, dict):
        child = value.get(key)
        if isinstance(child, dict):
            return child
    return None


def get_str(value: Json, key: str) -> str | None:
    if isinstance(value, dict):
        child = value.get(key)
        if isinstance(child, str):
            return child
    return None
