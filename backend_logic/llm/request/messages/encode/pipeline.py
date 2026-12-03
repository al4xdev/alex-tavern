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
    WireMessage,
)
from ...json_snapshot import snapshot
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: tuple[PromptMessage, ...]) -> Self:
        pipe = cls()
        pipe.container.input = tuple(initial)
        return pipe

    def serialize(self) -> Self:
        """Message -> ordered role/content; WireMessage -> exact ordered explicit fields.

        Validate textual form role/content, unique field names, ExtensionField names as
        strings excluding role/content, and finite/acyclic JSON kinds. Return
        detached PER-MESSAGE dictionaries; no cross-message mutable aliases, no defaults,
        coercion or remote-capability validation. Invalid data raises fixed MessageError.
        This does not certify downstream serializer depth/encoding constraints.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Message serialization requires input")
        documents: list[MessageDocument] = []
        try:
            for message in initial:
                document: dict[str, JsonValue] = {}
                if isinstance(message, Message):
                    if message.role not in (
                        "system",
                        "developer",
                        "user",
                        "assistant",
                    ) or not isinstance(message.content, str):
                        raise MessageError()
                    document = {"role": message.role, "content": message.content}
                elif isinstance(message, WireMessage):
                    if not isinstance(message.fields, tuple):
                        raise MessageError()
                    for item in message.fields:
                        if isinstance(item, RoleField):
                            name = "role"
                        elif isinstance(item, ContentField):
                            name = "content"
                        elif isinstance(item, ExtensionField):
                            name = item.name
                            if not isinstance(name, str) or name in ("role", "content"):
                                raise MessageError()
                        else:
                            raise MessageError()
                        if name in document:
                            raise MessageError()
                        document[name] = item.value
                else:
                    raise MessageError()
                owned_document = snapshot(document)
                if not isinstance(owned_document, dict):
                    raise MessageError()
                documents.append(MessageDocument(owned_document))
        except Exception:
            raise MessageError() from None
        self.container.documents = tuple(documents)
        return self

    def materialize(self) -> tuple[MessageDocument, ...]:
        if self.container.documents is None:
            raise RuntimeError("Message encoding requires serialized documents")
        return self.container.documents
