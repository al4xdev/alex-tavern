from dataclasses import dataclass, field
from typing import Literal

from backend_logic.storage.files import JsonValue

from ..schema.contracts import AdmittedSchema
from ..value.contracts import CheckedValue


@dataclass(frozen=True)
class DecodedJson:
    """Finite acyclic decoded JSON. Parsing/budgets happen upstream, not here."""

    value: JsonValue = field(repr=False)


@dataclass(frozen=True)
class Input:
    decoded: DecodedJson = field(repr=False)
    schema: AdmittedSchema | None = field(repr=False)
    root: Literal["object", "any_json"]


@dataclass(frozen=True)
class ObjectOutput:
    value: dict[str, JsonValue] = field(repr=False)
    checked_schema: AdmittedSchema | None = field(repr=False)
    kind: Literal["object"] = field(default="object", init=False)


@dataclass(frozen=True)
class ValueOutput:
    value: JsonValue = field(repr=False)
    checked_schema: AdmittedSchema | None = field(repr=False)
    kind: Literal["any_json"] = field(default="any_json", init=False)


type Output = ObjectOutput | ValueOutput


class RootShapeError(ValueError):
    def __init__(self) -> None:
        super().__init__("Structured response requires an object root")


class AdmissionResultError(RuntimeError):
    """Private recovery data after admission; never a signal to regenerate the response."""

    def __init__(self, initial: Input, checked: CheckedValue | None) -> None:
        super().__init__("Structured response result failed")
        self.initial = initial
        self.checked = checked
        self.retryable: Literal[False] = False
