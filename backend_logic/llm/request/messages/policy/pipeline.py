from typing import Self

from backend_logic.storage.files import JsonValue

from ...contracts import MessageDocument, MessageError, PromptMessage
from ..decode.run import run as decode_messages
from ..encode.run import run as encode_messages
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def detach(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Message policy requires input")
        self.container.documents = list(encode_messages(self.container.input.messages))
        return self

    def instruct(self) -> Self:
        """Source client107–120: first role=='system', missing content defaults only locally ''.

        Test exact instruction membership before rstrip. String/list/dict membership is
        meaningful; if absent, only str supports rstrip+instruction. Scalar/null or
        container without instruction fails fixed MessageError. A list containing the
        instruction or dict with it as KEY survives unchanged, like source; no coercion.
        No system: prepend role/content with instruction.strip(). Preserve every other
        field/message/order; adding absent content appends that key. This is source
        substring behavior, NOT universal idempotence on re-entered Fresh messages.
        """
        initial, documents = self.container.input, self.container.documents
        if initial is None or documents is None:
            raise RuntimeError("Message instructions require detached documents")
        instruction = initial.instruction
        if not isinstance(instruction, str):
            raise MessageError()
        for document in documents:
            if document.get("role") != "system":
                continue
            content = document.get("content", "")
            if not isinstance(content, (str, list, dict)):
                raise MessageError()
            # Container membership is intentional source behavior, not block extraction.
            if instruction not in content:
                if not isinstance(content, str):
                    raise MessageError()
                document["content"] = content.rstrip() + instruction
            break
        else:
            documents.insert(0, MessageDocument({"role": "system", "content": instruction.strip()}))
        self.container.applied = True
        return self

    def classify(self) -> Self:
        if not self.container.applied or self.container.documents is None:
            raise RuntimeError("Message policy classification requires applied instructions")
        documents: list[JsonValue] = list(self.container.documents)
        self.container.messages = decode_messages(documents)
        return self

    def materialize(self) -> tuple[PromptMessage, ...]:
        if self.container.messages is None:
            raise RuntimeError("Message policy requires classified output")
        return self.container.messages
