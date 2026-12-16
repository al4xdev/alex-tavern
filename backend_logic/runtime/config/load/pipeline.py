from _thread import RLock
from typing import Literal, Self

from backend_logic.storage.files import FileStore, PublicationStatus

from ..decode import run as decoding
from ..defaults import run as defaults
from ..providers.contracts import Registry
from ..save import run as saving
from .container import Container
from .contracts import Created, Existing, Found, Missing, Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: FileStore) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def read_current(self, *, relative_path: Literal["config.json"]) -> Self:
        """Read once under owner lock. Only FileNotFoundError produces Missing.

        Successful JSON null is Found(None), not absence. Propagate corrupt/unsupported
        JSON, symlink and I/O errors without rewriting anything or supplying defaults.
        No separate exists/read race and no cache/global lookup.
        """
        if self.container.input is None:
            raise RuntimeError("config read requires store")
        try:
            document = self.container.input.read_json(relative_path)
        except FileNotFoundError:
            self.container.read = Missing()
        else:
            self.container.read = Found(document)
        return self

    def decode_current(self, *, registry: Registry) -> Self:
        if not isinstance(self.container.read, Found):
            raise RuntimeError("existing decode requires completed present read")
        self.container.configuration = decoding.run(self.container.read.document, registry=registry)
        return self

    def prepare_defaults(self, *, registry: Registry) -> Self:
        if not isinstance(self.container.read, Missing):
            raise RuntimeError("default creation requires completed absence")
        self.container.defaults = defaults.run(registry)
        return self

    def publish_defaults(self, *, registry: Registry, lock: RLock) -> Self:
        if self.container.input is None or self.container.defaults is None:
            raise RuntimeError("default publication requires store and candidate")
        # Admitted typed result requires validation here, unlike the old unchecked first-boot write.
        self.container.created = saving.run(
            self.container.defaults, registry=registry, store=self.container.input, lock=lock
        )
        self.container.configuration = self.container.created.configuration
        return self

    def materialize(self) -> Output:
        """Require configuration and completed read; Existing has no write receipt.

        Missing branch requires completed save with matching DURABLE publication/receipt;
        emit Created preserving that exact receipt. No replay on result failure.
        """
        if self.container.configuration is None or self.container.read is None:
            raise RuntimeError("config load result requires configuration and completed read")
        if isinstance(self.container.read, Found):
            if self.container.created is not None:
                raise RuntimeError("existing config result cannot include a creation receipt")
            return Existing(self.container.configuration)
        created = self.container.created
        if created is None:
            raise RuntimeError("created config result requires completed save")
        if created.configuration is not self.container.configuration:
            raise RuntimeError("created config result must preserve saved configuration")
        if (
            created.publication is not PublicationStatus.DURABLE
            or created.receipt.status is not PublicationStatus.DURABLE
        ):
            raise RuntimeError("created config result requires durable publication and receipt")
        return Created(self.container.configuration, created.publication, created.receipt)
