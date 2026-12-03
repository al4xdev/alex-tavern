from typing import Self

from backend_logic.storage.files import JsonValue

from ...contracts import (
    ContentField,
    ExtensionField,
    Message,
    MessageDocument,
    MessageError,
    PromptMessage,
    RoleField,
    WireField,
    WireMessage,
)
from ...json_snapshot import snapshot
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: JsonValue) -> Self:
        pipe = cls()
        pipe.container.input = initial
        pipe.container.received = True
        return pipe

    def admit_documents(self) -> Self:
        """Require list of JSON objects; empty is legal here (SDK owns nonempty admission).

        Detach EACH object independently, preserve key order/absence/null and finite JSON
        values. Reject nonobjects, cycles/nonfinite/non-JSON values with fixed
        MessageError before dispatch, not the source's possible post-dispatch log crash.
        Do not convert keys/content or certify downstream serializer depth/encoding limits.
        """
        if not self.container.received:
            raise RuntimeError("Message admission requires input")
        initial = self.container.input
        documents: list[MessageDocument] = []
        try:
            if not isinstance(initial, list):
                raise MessageError()
            for document in initial:
                if not isinstance(document, dict):
                    raise MessageError()
                owned_document = snapshot(document)
                if not isinstance(owned_document, dict):
                    raise MessageError()
                documents.append(MessageDocument(owned_document))
        except Exception:
            raise MessageError() from None
        self.container.documents = tuple(documents)
        return self

    def classify(self) -> Self:
        """Exactly ordered role/content keys, four known roles and str content -> Message.

        Every other object -> WireMessage with ordered RoleField/ContentField/ExtensionField.
        Do not infer tool/vision semantics, stringify content, fill absent keys, reorder
        extras or reject vendor roles. Input dictionaries never survive as domain records.
        """
        documents = self.container.documents
        if documents is None:
            raise RuntimeError("Message classification requires admitted documents")
        messages: list[PromptMessage] = []
        for document in documents:
            role, content = document.get("role"), document.get("content")
            textual: Message | None = None
            if tuple(document) == ("role", "content") and isinstance(content, str):
                if role == "system":
                    textual = Message("system", content)
                elif role == "developer":
                    textual = Message("developer", content)
                elif role == "user":
                    textual = Message("user", content)
                elif role == "assistant":
                    textual = Message("assistant", content)
            if textual is not None:
                messages.append(textual)
                continue
            fields: list[WireField] = []
            for name, value in document.items():
                if name == "role":
                    fields.append(RoleField(value))
                elif name == "content":
                    fields.append(ContentField(value))
                else:
                    fields.append(ExtensionField(name, value))
            messages.append(WireMessage(tuple(fields)))
        self.container.messages = tuple(messages)
        return self

    def materialize(self) -> tuple[PromptMessage, ...]:
        if self.container.messages is None:
            raise RuntimeError("Message decoding requires classified fields")
        return self.container.messages
