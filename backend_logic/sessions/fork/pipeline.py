from collections.abc import Callable
from copy import deepcopy
from typing import Self

from backend_logic.storage.files import FileStore

from ..publish import run as publishing
from ..publish.contracts import Input as PublishInput
from ..state.contracts import SessionId
from ..state.load import run as loading
from .container import Container, Stage
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Fork-session step requires stage {stage}")

    def load(self, *, store: FileStore) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Fork session requires input")
        self.container.source = loading.run(initial.session_id, store=store).state
        self.container.stage = "loaded"
        return self

    def copy_checkpoints(
        self, *, store: FileStore, new_session_id: Callable[[], SessionId]
    ) -> Self:
        self._require("loaded")
        initial, source = self.container.input, self.container.source
        if initial is None:
            raise RuntimeError("Fork session requires loaded state")
        if source is None:
            self.container.new_id = None
            self.container.stage = "published"
            return self
        new_id = new_session_id()
        for entry in source.compaction_stack:
            src_rel = f"sessions/{initial.session_id}/backups/compaction.{entry.checkpoint_id}.json"
            dst_rel = f"sessions/{new_id}/backups/compaction.{entry.checkpoint_id}.json"
            if store.path(dst_rel).exists():
                raise FileExistsError(f"Compaction checkpoint {entry.checkpoint_id} already exists")
            checkpoint = store.read_json(src_rel)
            store.write_json(dst_rel, checkpoint)
        self.container.new_id = new_id
        self.container.stage = "copied"
        return self

    def publish_state(self, *, store: FileStore) -> Self:
        if self.container.stage == "published":
            return self
        self._require("copied")
        source, new_id = self.container.source, self.container.new_id
        if source is None or new_id is None:
            raise RuntimeError("Fork session publish requires copied state and new identity")
        forked = deepcopy(source)
        forked.session_id = new_id
        forked.revision = 0
        publishing.run(PublishInput(forked, checkpoint=None), store=store)
        self.container.stage = "published"
        return self

    def materialize(self) -> SessionId | None:
        self._require("published")
        return self.container.new_id
