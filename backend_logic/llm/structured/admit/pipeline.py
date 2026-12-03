from typing import Self

from ..value import run as validating
from ..value.contracts import Input as ValidationInput
from .container import Container
from .contracts import Input, ObjectOutput, Output, RootShapeError, ValueOutput


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def require_root(self) -> Self:
        """Enforce requested object root or allow any decoded JSON, including null.

        Object restriction realizes chat_completion_json's documented return shape;
        old source cast alone was not a runtime check. No implicit repair/default {}.
        Wrong shape raises RootShapeError before schema checking. Preserve input.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("root admission requires decoded response input")
        if initial.root == "object" and not isinstance(initial.decoded.value, dict):
            raise RootShapeError()
        self.container.root_checked = True
        return self

    def validate_schema(self) -> Self:
        if self.container.input is None or self.container.root_checked is None:
            raise RuntimeError("response schema checking requires admitted root shape")
        if self.container.input.schema is not None:
            self.container.checked = validating.run(
                ValidationInput(
                    self.container.input.decoded.value,
                    self.container.input.schema,
                )
            )
        self.container.schema_processed = True
        return self

    def materialize(self) -> Output:
        """Require root gate and explicit schema branch completion; no partial output.

        Schema present requires CheckedValue for that same value/schema. Schema absent
        means only decoded JSON/root admitted, never invent a universal schema check.
        Return ObjectOutput or ValueOutput to preserve requested shape knowledge.
        Output stays a provider wire value; role-domain admission/privacy still pending.
        No provider retry, persistence, diagnostics or mutation is performed here.
        """
        initial = self.container.input
        if initial is None or self.container.root_checked is not True:
            raise RuntimeError("response result requires admitted root shape")
        if self.container.schema_processed is not True:
            raise RuntimeError("response result requires completed schema branch")
        checked = self.container.checked
        if initial.schema is None:
            if checked is not None:
                raise RuntimeError("schema-free response cannot carry schema validation")
        elif (
            checked is None
            or checked.value is not initial.decoded.value
            or checked.schema is not initial.schema
        ):
            raise RuntimeError("response result requires matching value and schema validation")
        if initial.root == "object":
            if not isinstance(initial.decoded.value, dict):
                raise RuntimeError("admitted response object root changed before result")
            return ObjectOutput(initial.decoded.value, initial.schema)
        return ValueOutput(initial.decoded.value, initial.schema)
