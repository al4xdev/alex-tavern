import json
from typing import Self

from backend_logic.storage.files import FileStore, JsonValue

from ..state.contracts import SessionId
from ..state.decode import run as decoding
from ..state.decode.contracts import Input as DecodeInput
from ..state.schema import SESSION_SCHEMA_VERSION
from .container import Container, Stage
from .contracts import CharacterSummary, Input, SessionSummary


def _incompatible_summary(
    folder_name: str, data: dict[str, JsonValue], found_version: int
) -> SessionSummary:
    raw_sid = data.get("session_id")
    session_id = raw_sid if isinstance(raw_sid, str) else folder_name
    names: list[CharacterSummary] = []
    raw_chars = data.get("characters")
    if isinstance(raw_chars, dict):
        for cdata in raw_chars.values():
            if isinstance(cdata, dict):
                mind = cdata.get("mind")
                if isinstance(mind, dict):
                    name = mind.get("name")
                    if isinstance(name, str):
                        names.append(CharacterSummary(name))
    raw_scene = data.get("scene")
    scene_location = ""
    if isinstance(raw_scene, dict):
        loc = raw_scene.get("location")
        if isinstance(loc, str):
            scene_location = loc
    raw_history = data.get("history")
    turn_count = len(raw_history) if isinstance(raw_history, list) else 0
    raw_created = data.get("created_at")
    created_at = raw_created if isinstance(raw_created, str) else ""
    raw_rev = data.get("revision")
    revision = raw_rev if type(raw_rev) is int else 0
    raw_stack = data.get("compaction_stack")
    compaction_depth = len(raw_stack) if isinstance(raw_stack, list) else 0
    return SessionSummary(
        session_id=session_id,
        characters=names,
        scene_location=scene_location,
        turn_count=turn_count,
        created_at=created_at,
        revision=revision,
        compaction_depth=compaction_depth,
        schema_version=found_version,
        compatible=False,
    )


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
            raise RuntimeError(f"List-sessions step requires stage {stage}")

    def scan(self, *, store: FileStore) -> Self:
        self._require("empty")
        sessions_dir = store.path("sessions")
        summaries: list[SessionSummary] = []
        if sessions_dir.is_dir():
            for entry in sessions_dir.iterdir():
                if not entry.is_dir():
                    continue
                try:
                    raw = store.read_json(f"sessions/{entry.name}/state.json")
                except FileNotFoundError, json.JSONDecodeError, ValueError, OSError:
                    continue
                if not isinstance(raw, dict):
                    continue
                raw_version = raw.get("schema_version")
                found_version = raw_version if type(raw_version) is int else 1
                if found_version != SESSION_SCHEMA_VERSION:
                    summaries.append(_incompatible_summary(entry.name, raw, found_version))
                    continue
                try:
                    state = decoding.run(DecodeInput(raw, SessionId(entry.name)))
                except KeyError, TypeError, ValueError:
                    continue
                summaries.append(
                    SessionSummary(
                        session_id=state.session_id,
                        characters=[
                            CharacterSummary(character.mind.name)
                            for character in state.characters.values()
                        ],
                        scene_location=state.scene.location,
                        turn_count=sum(len(item.records) for item in state.history.inputs),
                        created_at=state.created_at,
                        revision=state.revision,
                        compaction_depth=len(state.compaction_stack),
                        schema_version=state.schema_version,
                        compatible=True,
                    )
                )
        self.container.summaries = summaries
        self.container.stage = "scanned"
        return self

    def sort(self) -> Self:
        self._require("scanned")
        if self.container.summaries is None:
            raise RuntimeError("List-sessions sort requires scanned summaries")
        self.container.summaries.sort(key=lambda item: item.created_at, reverse=True)
        self.container.stage = "sorted"
        return self

    def materialize(self) -> list[SessionSummary]:
        self._require("sorted")
        if self.container.summaries is None:
            raise RuntimeError("List sessions has not completed sorting")
        return self.container.summaries
