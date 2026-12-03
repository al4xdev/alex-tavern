from _thread import RLock
from typing import Self

from backend_logic.storage.files import AtomicWriteError, FileStore, JsonValue, PublicationStatus

from ..load import run as loading
from ..load.contracts import Created
from ..providers.contracts import Registry
from ..save import run as saving
from ..save.contracts import ConfigResultError
from .container import Container
from .contracts import Output
from .merge import run as merging
from .merge.contracts import Input as MergeInput


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: dict[str, JsonValue]) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def load_current(self, *, store: FileStore, registry: Registry, lock: RLock) -> Self:
        self.container.stage = "load"
        try:
            self.container.loaded = loading.run(store, registry=registry, lock=lock)
        except (AtomicWriteError, ConfigResultError) as error:
            self.container.creation_receipt = error.receipt
            raise
        if isinstance(self.container.loaded, Created):
            self.container.creation_receipt = self.container.loaded.receipt
        self.container.completed = "load"
        return self

    def merge_submission(self, *, registry: Registry) -> Self:
        self.container.stage = "merge"
        if self.container.loaded is None or self.container.input is None:
            raise RuntimeError("config merge requires completed load and submitted object")
        self.container.candidate = merging.run(
            MergeInput(self.container.loaded.configuration, self.container.input), registry=registry
        )
        self.container.completed = "merge"
        return self

    def save_replacement(self, *, store: FileStore, registry: Registry, lock: RLock) -> Self:
        self.container.stage = "save"
        if self.container.candidate is None:
            raise RuntimeError("config replacement requires merged candidate")
        try:
            self.container.saved = saving.run(
                self.container.candidate, registry=registry, store=store, lock=lock
            )
        except (AtomicWriteError, ConfigResultError) as error:
            self.container.replacement_receipt = error.receipt
            raise
        self.container.replacement_receipt = self.container.saved.receipt
        self.container.completed = "save"
        return self

    def materialize(self) -> Output:
        """Require completed save and matching DURABLE receipt; retain both known effects.

        No runtime/client/Runner replacement or public projection here. Result failure
        must carry the successful replacement receipt, not invite repeating the save.
        """
        saved = self.container.saved
        if self.container.completed != "save" or saved is None:
            raise RuntimeError("config update result requires completed save")
        if saved.receipt is not self.container.replacement_receipt:
            raise RuntimeError("config update result requires matching replacement receipt")
        if (
            saved.publication is not PublicationStatus.DURABLE
            or saved.receipt.status is not PublicationStatus.DURABLE
        ):
            raise RuntimeError("config update result requires durable replacement")
        return Output(
            saved.configuration,
            saved.publication,
            self.container.creation_receipt,
            saved.receipt,
        )
