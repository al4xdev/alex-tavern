from dataclasses import dataclass, field
from typing import Literal

from backend_logic.storage.files import JsonValue

from ..schema.contracts import AdmittedSchema


@dataclass(frozen=True)
class Property:
    name: str = field(repr=False)


@dataclass(frozen=True)
class Index:
    value: int


type Path = tuple[Property | Index, ...]


@dataclass(frozen=True)
class Input:
    """Finite acyclic JSON from decoding; owner keeps value/schema stable through use.

    JSON is the dynamic provider-response boundary, NOT an application domain record.
    Role-specific decoding must still produce its own typed intent/result records.
    """

    value: JsonValue = field(repr=False)
    schema: AdmittedSchema = field(repr=False)
    path: Path = field(default=(), repr=False)


@dataclass(frozen=True)
class CheckedValue:
    value: JsonValue = field(repr=False)
    schema: AdmittedSchema = field(repr=False)


type ErrorCode = Literal[
    "type",
    "enum",
    "const",
    "string_length",
    "pattern",
    "number_bounds",
    "required",
    "additional_property",
    "array_length",
]


class ValueValidationError(ValueError):
    """Fixed code outward; path is private diagnostic data, not public prose."""

    def __init__(self, code: ErrorCode, path: Path) -> None:
        super().__init__(code)
        self.code = code
        self.path = path


class ValueResultError(RuntimeError):
    """Internal terminal failure, not evidence that regenerating output could fix it."""

    def __init__(self, initial: Input) -> None:
        super().__init__("Structured value result failed")
        self.initial = initial
        self.retryable: Literal[False] = False
