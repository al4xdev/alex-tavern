from typing import Literal, Self

from backend_logic.storage.files import AtomicWriteError, FileStore, JsonValue, PublicationStatus

from ..decode import run as decoding
from ..encode import run as encoding
from ..providers.contracts import Registry
from .container import Container
from .contracts import Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: JsonValue) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def decode_config(self, *, registry: Registry) -> Self:
        self.container.configuration = decoding.run(self.container.input, registry=registry)
        return self

    def encode_config(self) -> Self:
        if self.container.configuration is None:
            raise RuntimeError("config publication requires admitted configuration")
        self.container.document = encoding.run(self.container.configuration)
        return self

    def commit(self, *, store: FileStore, relative_path: Literal["config.json"]) -> Self:
        """Require document/configuration and owner lock; write once, retaining WriteReceipt.

        AtomicWriteError propagates unchanged in all three publication states. No
        retries, public projection or runtime/client replacement. Keep lock through
        publication; do not release while a cancellable offloaded write still runs.
        """
        if self.container.configuration is None or self.container.document is None:
            raise RuntimeError("config publication requires admitted configuration and document")
        if self.container.receipt is not None:
            raise RuntimeError("config publication has already been attempted")
        try:
            self.container.receipt = store.write_json(relative_path, self.container.document)
        except AtomicWriteError as error:
            # Preserve publication knowledge even when the store raises after replacement.
            self.container.receipt = error.receipt
            raise
        return self

    def materialize(self) -> Output:
        """Require configuration and DURABLE receipt; partial publication is not success."""
        if self.container.configuration is None or self.container.receipt is None:
            raise RuntimeError("config save output requires admitted configuration and receipt")
        if self.container.receipt.status is not PublicationStatus.DURABLE:
            raise RuntimeError("config save output requires durable publication")
        return Output(
            self.container.configuration, PublicationStatus.DURABLE, self.container.receipt
        )
