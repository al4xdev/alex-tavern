"""Strict reading of persisted JSON objects for the session/checkpoint codecs.

Admission is exact: every declared key present, no unknown key, no coercion. `bool` is
never an integer and an integer is never a float (the encoders always write floats with
a fraction). The Source coerced with `int()`/`float()`/`str()` in places and ignored unknown
top-level keys (S20); D refuses instead.

Errors name the dotted path and the expected shape only, never a value: persisted text
may be private (thoughts, memories, sheets).
"""

from collections.abc import Sequence

from .files import JsonValue


class WireError(ValueError):
    """A persisted document does not have the exact current shape."""


def obj(value: JsonValue, path: str) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise WireError(f"{path} must be an object")
    return value


def array(value: JsonValue, path: str) -> list[JsonValue]:
    if not isinstance(value, list):
        raise WireError(f"{path} must be an array")
    return value


def string(value: JsonValue, path: str) -> str:
    if not isinstance(value, str):
        raise WireError(f"{path} must be a string")
    return value


def optional_string(value: JsonValue, path: str) -> str | None:
    return None if value is None else string(value, path)


def integer(value: JsonValue, path: str) -> int:
    if type(value) is not int:
        raise WireError(f"{path} must be an integer")
    return value


def boolean(value: JsonValue, path: str) -> bool:
    if type(value) is not bool:
        raise WireError(f"{path} must be a boolean")
    return value


def real(value: JsonValue, path: str) -> float:
    if type(value) is not float:
        raise WireError(f"{path} must be a float")
    return value


def strings(value: JsonValue, path: str) -> list[str]:
    return [string(item, f"{path}[{index}]") for index, item in enumerate(array(value, path))]


def string_map(value: JsonValue, path: str) -> dict[str, str]:
    return {key: string(item, f"{path}.{key}") for key, item in obj(value, path).items()}


class Fields:
    """One object with EXACTLY `keys`; accessors read declared keys only."""

    def __init__(self, value: JsonValue, path: str, keys: Sequence[str]) -> None:
        self.path = path
        self.values = obj(value, path)
        declared = set(keys)
        missing = [key for key in keys if key not in self.values]
        if missing:
            raise WireError(f"{path}.{missing[0]} is missing")
        if self.values.keys() - declared:
            raise WireError(f"{path} has unknown fields")
        self.keys = declared

    def at(self, key: str) -> str:
        return f"{self.path}.{key}"

    def value(self, key: str) -> JsonValue:
        if key not in self.keys:
            raise KeyError(key)
        return self.values[key]

    def obj(self, key: str) -> dict[str, JsonValue]:
        return obj(self.value(key), self.at(key))

    def array(self, key: str) -> list[JsonValue]:
        return array(self.value(key), self.at(key))

    def string(self, key: str) -> str:
        return string(self.value(key), self.at(key))

    def optional_string(self, key: str) -> str | None:
        return optional_string(self.value(key), self.at(key))

    def integer(self, key: str) -> int:
        return integer(self.value(key), self.at(key))

    def boolean(self, key: str) -> bool:
        return boolean(self.value(key), self.at(key))

    def real(self, key: str) -> float:
        return real(self.value(key), self.at(key))

    def strings(self, key: str) -> list[str]:
        return strings(self.value(key), self.at(key))

    def string_map(self, key: str) -> dict[str, str]:
        return string_map(self.value(key), self.at(key))
