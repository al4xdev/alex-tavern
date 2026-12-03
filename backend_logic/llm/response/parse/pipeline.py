import json
from math import isfinite
from typing import Self, TypeGuard

from backend_logic.storage.files import JsonValue

from ...request.contracts import JsonObject, JsonSchema, JsonSchemaEnvelope, Text
from ...structured.admit import run as admitting
from ...structured.admit.contracts import DecodedJson
from ...structured.admit.contracts import Input as AdmissionInput
from .container import Container
from .contracts import ContentError, Input, Output, TextOutput


def _json_array(value: object) -> TypeGuard[list[object]]:
    return type(value) is list


def _json_object(value: object) -> TypeGuard[dict[object, object]]:
    return type(value) is dict


def _finite_json(value: object) -> TypeGuard[JsonValue]:
    """Narrow the decoder's acyclic result without adding a recursion limit."""
    pending: list[object] = [value]
    while pending:
        item = pending.pop()
        if item is None or type(item) in (bool, int, str):
            continue
        if type(item) is float:
            if not isfinite(item):
                raise ContentError("nonfinite")
        elif _json_array(item):
            pending.extend(item)
        elif _json_object(item):
            for key, child in item.items():
                if type(key) is not str:
                    return False
                pending.append(child)
        else:
            return False
    return True


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def preserve_text(self) -> Self:
        if self.container.input is None or not isinstance(self.container.input.response, Text):
            raise RuntimeError("Text preservation requires a text response contract")
        self.container.output = TextOutput(self.container.input.content)
        return self

    def decode_content(self) -> Self:
        """Require structured response; parse provider-selected content exactly once.

        Source client253/356 uses json.loads, no fences, regex extraction or repair.
        Preserve last duplicate-key value and whitespace/string/numeric content.
        Contain the library's unknown value ONLY at this actual JSON ingestion boundary;
        validate recursive JSON shape and finite numbers before DecodedJson. No object
        bags outside ingress, no cast/Any/ignore. Decoder recursion failure is depth;
        lexical failure json; nonfinite numbers nonfinite. Fixed ContentError messages,
        no raw content in errors. Nonfinite rejection deliberately satisfies the already
        accepted DecodedJson contract, not source json.loads' permissive NaN behavior.
        No role normalization, schema changes, private-field filtering or I/O here.
        """
        initial = self.container.input
        if initial is None or not isinstance(
            initial.response, (JsonObject, JsonSchema, JsonSchemaEnvelope)
        ):
            raise RuntimeError("JSON decoding requires a structured response contract")
        try:
            value: object = json.loads(initial.content)
            if not _finite_json(value):
                raise RuntimeError("JSON decoder returned an unsupported value")
        except json.JSONDecodeError:
            raise ContentError("json") from None
        except RecursionError:
            raise ContentError("depth") from None
        self.container.decoded = DecodedJson(value)
        return self

    def admit_content(self) -> Self:
        if self.container.input is None or self.container.decoded is None:
            raise RuntimeError("Content admission requires decoded provider JSON")
        response = self.container.input.response
        if isinstance(response, JsonObject):
            initial = AdmissionInput(self.container.decoded, None, "object")
        elif isinstance(response, (JsonSchema, JsonSchemaEnvelope)):
            initial = AdmissionInput(self.container.decoded, response.definition, "any_json")
        else:
            raise RuntimeError("Text does not enter structured admission")
        self.container.output = admitting.run(initial)
        return self

    def materialize(self) -> Output:
        if self.container.output is None:
            raise RuntimeError("Provider content has not been admitted")
        return self.container.output
