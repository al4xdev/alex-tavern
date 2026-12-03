from dataclasses import dataclass
from typing import Literal

from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, array, obj, string

type RetainableOperation = Literal["suggestions", "opening-suggestions"]


@dataclass(frozen=True, repr=False)
class MoveSuggestion:
    speech: str
    thought: str
    action: str


@dataclass(frozen=True, repr=False)
class SuggestionsPayload:
    suggestions: list[MoveSuggestion]


@dataclass(frozen=True, repr=False)
class OpeningSuggestionsPayload:
    suggestions: list[str]


type RetainablePayload = SuggestionsPayload | OpeningSuggestionsPayload


def encode_payload(payload: RetainablePayload) -> JsonValue:
    if isinstance(payload, SuggestionsPayload):
        return {
            "suggestions": [
                {"speech": item.speech, "thought": item.thought, "action": item.action}
                for item in payload.suggestions
            ]
        }
    return {"suggestions": list(payload.suggestions)}


def decode_payload(operation: RetainableOperation, document: JsonValue) -> RetainablePayload:
    fields = Fields(document, "payload", ("suggestions",))
    items = array(fields.value("suggestions"), fields.at("suggestions"))
    if operation == "suggestions":
        suggestions: list[MoveSuggestion] = []
        for index, raw_item in enumerate(items):
            entry = Fields(
                raw_item, f"payload.suggestions[{index}]", ("speech", "thought", "action")
            )
            suggestions.append(
                MoveSuggestion(
                    entry.string("speech"), entry.string("thought"), entry.string("action")
                )
            )
        return SuggestionsPayload(suggestions)
    return OpeningSuggestionsPayload(
        [string(raw_item, f"payload.suggestions[{index}]") for index, raw_item in enumerate(items)]
    )


def validate_presentation_document(document: JsonValue) -> dict[str, JsonValue]:
    root = obj(document, "presentation")
    if set(root) != {"schema_version", "operations"}:
        raise ValueError("Invalid presentation document keys")
    version = root.get("schema_version")
    if type(version) is not int or version != 1:
        raise ValueError("Unsupported presentation schema")
    operations = root.get("operations")
    if not isinstance(operations, dict):
        raise ValueError("Presentation operations must be an object")
    return root
