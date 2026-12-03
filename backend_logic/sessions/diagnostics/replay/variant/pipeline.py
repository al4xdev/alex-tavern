from copy import deepcopy
from dataclasses import replace
from typing import Self

from backend_logic.llm.request.contracts import (
    ContentField,
    Message,
    PromptMessage,
    RequestBody,
    RoleField,
    WireMessage,
)
from backend_logic.llm.request.messages.encode.run import run as encode_messages
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.storage.files import JsonValue

from ..contracts import ReplayError
from .container import Container
from .contracts import Input, Variant

# Provider adapters append the schema instruction after this separator; edits apply
# only to the instruction BODY before it (source replay.SCHEMA_TAIL_MARKER).
_SCHEMA_TAIL_MARKER = "\n\nReturn only one JSON object"


def _is_instruction(message: PromptMessage) -> bool:
    if isinstance(message, Message):
        return message.role in ("system", "developer")
    return any(
        isinstance(item, RoleField) and item.value in ("system", "developer")
        for item in message.fields
    )


def _content(message: PromptMessage) -> str:
    if isinstance(message, Message):
        return message.content
    values = [item.value for item in message.fields if isinstance(item, ContentField)]
    if len(values) != 1 or not isinstance(values[0], str):
        raise ReplayError("Recorded call has no textual system message")
    return values[0]


def _with_content(message: PromptMessage, content: str) -> PromptMessage:
    if isinstance(message, Message):
        return replace(message, content=content)
    return WireMessage(
        tuple(
            ContentField(content) if isinstance(item, ContentField) else item
            for item in message.fields
        )
    )


def _encoded(messages: tuple[PromptMessage, ...]) -> list[JsonValue]:
    documents: list[JsonValue] = []
    documents.extend(encode_messages(messages))
    return documents


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        recorded = initial.recorded
        pipe.container.messages = recorded.messages
        # Owned copy: edits must never mutate the decoded source record.
        pipe.container.body = RequestBody(deepcopy(recorded.body))
        pipe.container.output_tokens = recorded.output_tokens
        return pipe

    def edit_instruction(self) -> Self:
        """Exactly one instruction message; replace_old must occur once in its body."""
        initial, messages = self.container.input, self.container.messages
        if initial is None or messages is None:
            raise RuntimeError("Instruction editing requires input")
        if initial.replace_new and not initial.replace_old:
            raise ReplayError("replace_new requires replace_old")
        if not (initial.append_to_system or initial.replace_old):
            return self
        positions = [index for index, item in enumerate(messages) if _is_instruction(item)]
        if len(positions) != 1:
            raise ReplayError("Recorded call has no unambiguous instruction message")
        position = positions[0]
        head, marker, tail = _content(messages[position]).partition(_SCHEMA_TAIL_MARKER)
        if initial.replace_old:
            if head.count(initial.replace_old) != 1:
                raise ReplayError("replace_old must occur exactly once in the instruction body")
            head = head.replace(initial.replace_old, initial.replace_new)
        if initial.append_to_system:
            head = head.rstrip("\n") + "\n" + initial.append_to_system.strip("\n") + "\n"
        edited = list(messages)
        edited[position] = _with_content(messages[position], head + marker + tail)
        self.container.messages = tuple(edited)
        return self

    def project_messages(self) -> Self:
        """Write edited messages into the ONE body key that equals the recorded projection."""
        initial, messages, body = (
            self.container.input,
            self.container.messages,
            self.container.body,
        )
        if initial is None or messages is None or body is None:
            raise RuntimeError("Message projection requires edited messages and body")
        if not (initial.append_to_system or initial.replace_old):
            return self
        recorded = _encoded(initial.recorded.messages)
        keys = [key for key in ("messages", "input") if key in body]
        if len(keys) != 1 or body[keys[0]] != recorded:
            raise ReplayError("Recorded payload lacks an unambiguous editable message projection")
        body[keys[0]] = _encoded(messages)
        return self

    def override_budget(self) -> Self:
        initial, body = self.container.input, self.container.body
        if initial is None or body is None:
            raise RuntimeError("Budget override requires input and body")
        recorded = int(initial.recorded.output_tokens)
        if not 0 < recorded <= 131072:
            raise ReplayError("Recorded output budget must be an integer in 1..131072")
        if initial.max_tokens:
            keys = [key for key in ("max_tokens", "max_output_tokens") if key in body]
            if len(keys) != 1:
                raise ReplayError("Recorded payload lacks an unambiguous output budget")
            body[keys[0]] = initial.max_tokens
            self.container.output_tokens = TokenCount(initial.max_tokens)
        return self

    def materialize(self) -> Variant:
        messages, body, tokens = (
            self.container.messages,
            self.container.body,
            self.container.output_tokens,
        )
        if messages is None or body is None or tokens is None:
            raise RuntimeError("Replay variant is incomplete")
        return Variant(messages, body, tokens)
