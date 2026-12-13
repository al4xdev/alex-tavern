"""`dev.alex-tavern.conversation-translator` in its compiled workspace: scope + model + this
plugin around the real core.

The real application serves over a temporary data root with this plugin's storage space;
the model is a scripted mock transport of the default provider. The mocked "translation"
prefixes each text with its target language, so every assertion can tell which boundary
translated what. Turns, reads, suggestions, openings and the presentation retry go through
HTTP, exactly as the frontend drives them.
"""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.conversation_translator import boundaries
from backend_logic.extensions.conversation_translator.contracts import (
    CHUNK_CHARS,
    MAX_READ_TRANSLATIONS,
)
from backend_logic.extensions.scope.operation import entered, loaded

from backend_frontend.http.server import open_app
from backend_logic.plugins.space import host as space_host
from backend_logic.plugins.space.contracts import SpaceSetup
from backend_logic.sessions.reader.contracts import ReaderHistory
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.load import run as loading
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.world.characters.contracts import ActorId

PLUGIN = "dev.alex-tavern.conversation-translator"
SECRET = "SEGREDO-PRIVADO-DE-BRUNO"
START: dict[str, JsonValue] = {
    "characters": {
        "C1": {"mind": {"name": "Ana", "personality": "observant"}, "body": {"name": "Ana"}},
        "C2": {"mind": {"name": "Bruno", "personality": "guarded"}, "body": {"name": "Bruno"}},
    },
    "scene": {
        "location": "Taverna do Porto",
        "time_of_day": "evening",
        "present_characters": ["C1", "C2", "Player"],
    },
    "controlled_character_id": "C1",
}
NARRATOR: dict[str, JsonValue] = {
    "scene_blocking": {
        "character_zones": {"Ana": "hearth", "Bruno": "doorway"},
        "action_location": "tavern main hall",
        "spatial_constraints": ["wooden counter"],
        "destination_reachable_this_beat": True,
    },
    "next_speakers": ["Bruno"],
    "perception_events": [
        {
            "event_kind": "observation",
            "subject_id": "Ana",
            "content": "Ana greets Bruno at the counter.",
            "witness_ids": ["Ana", "Bruno"],
        }
    ],
    "scene_update": None,
    "mood_updates": {},
    "physical_proposal": {
        "base_revision": 0,
        "base_front_revision": 0,
        "owner_front": None,
        "consulted_refs": [],
        "reads": [],
        "registrations": [],
        "transitions": [],
        "body_updates": [],
    },
    "zone_moves": None,
    "zone_link_updates": None,
    "decision_requests": [],
    "decision_responses": [],
    "time_skip_ticks": 0,
    "time_skip_summary": "",
    "manifested_event_index": None,
}
REPLIES = ("Good evening, Ana.", "The rain will not stop tonight.", "The ship is late.")


def _object(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return {str(key): item for key, item in value.items()}


def _list(value: object) -> list[object]:
    assert isinstance(value, list)
    return list(value)


def _reply(payload: JsonValue) -> httpx.Response:
    content = json.dumps(payload, ensure_ascii=False)
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def _json_schema(body: dict[str, object]) -> dict[str, object]:
    return _object(_object(body["response_format"])["json_schema"])


def _pinned(body: dict[str, object], token: str) -> int:
    """The Director schema pins each base revision to a single-value enum."""
    properties = _object(_object(_json_schema(body)["schema"])["properties"])
    proposal = _object(_object(properties["physical_proposal"])["properties"])
    enum = _object(proposal[token]).get("enum")
    return int(str(_list(enum)[0])) if enum else 0


def _perspective(body: dict[str, object]) -> httpx.Response:
    schema = _object(_json_schema(body)["schema"])
    people = _object(_object(schema["properties"])["people"])
    actor_ref = _object(_object(_object(people["items"])["properties"])["actor_ref"])
    refs = [str(ref) for ref in _list(actor_ref.get("enum", []))]
    return _reply(
        {"people": [{"actor_ref": ref, "known_name": ref, "reference": ref} for ref in refs]}
    )


@dataclass(frozen=True)
class Translation:
    direction: str
    slots: dict[str, str]
    body: str


def _translation(body: dict[str, object], raw: str) -> Translation:
    messages = [_object(message) for message in _list(body["messages"])]
    system = str(messages[0]["content"])
    direction = "pt-en" if "from Portuguese to English" in system else "en-pt"
    assert direction == "pt-en" or "from English to Portuguese" in system
    slots = _object(json.loads(str(messages[-1]["content"])))
    return Translation(direction, {key: str(value) for key, value in slots.items()}, raw)


def _translate(item: Translation) -> dict[str, str]:
    prefix = "EN:" if item.direction == "pt-en" else "PT:"
    return {slot: prefix + text for slot, text in item.slots.items()}


@dataclass
class Model:
    """Scripted provider; `translate` answers each translation request."""

    translate: Callable[[Translation], dict[str, str]] = _translate
    schemas: list[str] = field(default_factory=list)
    translations: list[Translation] = field(default_factory=list)
    narrator_bodies: list[str] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        raw = request.content.decode()
        body = _object(json.loads(raw))
        schema = str(_json_schema(body)["name"])
        self.schemas.append(schema)
        if schema == "conversation_translation":
            item = _translation(body, raw)
            self.translations.append(item)
            answer: dict[str, JsonValue] = dict(self.translate(item))
            return _reply(answer)
        if schema == "perspective_identity":
            return _perspective(body)
        if schema == "narrator_turn":
            self.narrator_bodies.append(raw)
            payload = json.loads(json.dumps(NARRATOR))
            proposal = payload["physical_proposal"]
            proposal["base_revision"] = _pinned(body, "base_revision")
            proposal["base_front_revision"] = _pinned(body, "base_front_revision")
            return _reply(payload)
        if schema == "prose_narration":
            count = self.schemas.count("prose_narration")
            return _reply({"narration": f"Ana waves at Bruno, time {count}."})
        if schema == "character_response":
            count = self.schemas.count("character_response")
            return _reply({"speech": REPLIES[count - 1], "thought": SECRET, "action_intent": None})
        if schema == "character_move_suggestions":
            return _reply(
                {
                    "suggestions": [
                        {"speech": "Let us sit.", "thought": "", "action_intent": None},
                        {"speech": "", "thought": "I watch.", "action_intent": "Looks at door"},
                        {"speech": "What a night.", "thought": "", "action_intent": None},
                    ]
                }
            )
        if schema == "scenario_opening_suggestions":
            return _reply(
                {
                    "suggestions": [
                        {
                            "event": "A gust of wind opens the tavern door.",
                            "conversation_hook": "Whoever is near the door has reason to comment.",
                        },
                        {
                            "event": "A glass falls and breaks near the counter.",
                            "conversation_hook": "Whoever notices the noise has reason to comment.",
                        },
                        {
                            "event": "Hurried steps come down the wooden stairs.",
                            "conversation_hook": "Whoever hears the steps has reason to comment.",
                        },
                    ]
                }
            )
        return httpx.Response(400, json={"error": f"unexpected schema: {schema}"})

    def factory(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def count(self, direction: str) -> int:
        return sum(1 for item in self.translations if item.direction == direction)


@dataclass
class Session:
    api: httpx.AsyncClient
    sid: SessionId
    data: Path

    @property
    def store_path(self) -> Path:
        return (
            self.data / "plugins" / "storage" / PLUGIN / "sessions" / self.sid / "translations.json"
        )

    def entries(self) -> dict[str, object]:
        if not self.store_path.exists():
            return {}
        document = _object(json.loads(self.store_path.read_text(encoding="utf-8")))
        assert document["contract_version"] == 2
        return _object(document["entries"])


@asynccontextmanager
async def started(
    tmp_path: Path, model: Model, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Session]:
    data = (tmp_path / "data").resolve()
    data.mkdir(parents=True, exist_ok=True)
    # Plugin spaces are process-wide; each test serves its own data root.
    monkeypatch.setattr(space_host, "_slot", [])
    spaces = space_host.install(SpaceSetup(data_root=data))
    async with (
        open_app(data_root=data, client_factory=model.factory, spaces=spaces) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as api,
    ):
        token = (await api.get("/bootstrap")).json()["access_token"]
        api.headers["X-Tavern-Token"] = token
        response = await api.post("/session/start", json=START)
        assert response.status_code == 200, response.text
        yield Session(api, SessionId(response.json()["session_id"]), data)


def _texts(value: object) -> list[str]:
    """Every string leaf of a JSON value."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _texts(item)]
    if isinstance(value, list):
        return [text for item in value for text in _texts(item)]
    return []


async def test_turn_input_and_presentation_are_translated_and_reads_reuse_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = Model()
    async with started(tmp_path, model, monkeypatch) as session:
        turn = await session.api.post(
            f"/session/{session.sid}/turn",
            json={"speech": "Boa noite, amigo.", "thought": "Preciso observar."},
        )
        assert turn.status_code == 200, turn.text
        body = _object(turn.json())

        # The engine received English: the Director prompt carries the translated input.
        (narrator,) = model.narrator_bodies
        assert "EN:Boa noite, amigo." in narrator
        assert "Boa noite, amigo." not in narrator.replace("EN:Boa noite, amigo.", "")

        # The reader receives Portuguese, structure unchanged.
        # The core projected the narration for the viewer before the wrapper saw it.
        narration = str(body["narration"])
        assert narration.startswith("PT:Ana waves at ")
        (response,) = [_object(item) for item in _list(body["character_responses"])]
        assert response["speech"] == "PT:" + REPLIES[0]
        # Labels and routing ids are not conversation text: never translated.
        assert not str(response["speaker"]).startswith("PT:") and response["character_id"] == "C2"
        assert response["thought"] is None and response["action_intent"] is None
        (beat,) = [_object(item) for item in _list(body["beats"])]
        assert beat["narration"] == body["narration"]
        assert _object(body["effective_input"]) == {
            "speech": "PT:EN:Boa noite, amigo.",
            "thought": "PT:EN:Preciso observar.",
            "action": "",
        }
        assert body["transformed_fields"] == ["speech", "thought"]

        # One input call, one output call; equal texts (beat and top level) share a slot.
        assert [item.direction for item in model.translations] == ["pt-en", "en-pt"]
        output = model.translations[1]
        assert sorted(output.slots.values()) == sorted(
            {
                narration.removeprefix("PT:"),
                REPLIES[0],
                "EN:Boa noite, amigo.",
                "EN:Preciso observar.",
            }
        )
        for item in model.translations:
            # No id, control marker, other character's thought or storage key in a prompt.
            assert set(item.slots) == {f"text{index}" for index in range(len(item.slots))}
            for forbidden in ('"C1"', '"C2"', "Player", "controlled", SECRET):
                assert forbidden not in item.body

        entries = session.entries()
        assert len(entries) == 6
        stored = session.store_path.read_text(encoding="utf-8")
        assert '"C1"' not in stored and SECRET not in stored
        turn_entries = [
            _object(entry) for entry in entries.values() if _object(entry)["boundary"] == "turn"
        ]
        assert {entry["operation_id"] for entry in turn_entries} != {None}
        assert {entry["turn_number"] for entry in turn_entries} == {1}

        # History and state: the projected rows' contents, translated; the turn's texts
        # are not all cached yet (rows carry the canonical wording).
        history = await session.api.get(f"/session/{session.sid}/history")
        assert history.status_code == 200, history.text
        rows = [_object(row) for row in _list(history.json())]
        assert rows and all(str(row["content"]).startswith("PT:") for row in rows)
        assert not any(str(row["speaker"]).startswith("PT:") for row in rows)
        calls = len(model.translations)
        state = await session.api.get(f"/session/{session.sid}/state")
        assert state.status_code == 200, state.text
        state_rows = [_object(row) for row in _list(_object(state.json())["history"])]
        assert [row["content"] for row in state_rows] == [row["content"] for row in rows]
        # Same viewer, same texts: served from the cache, no model call.
        assert len(model.translations) == calls
        again = await session.api.get(f"/session/{session.sid}/history")
        assert again.json() == history.json() and len(model.translations) == calls

        journal = (session.data / "plugins" / "events.jsonl").read_text(encoding="utf-8")
        saved = [
            _object(json.loads(line))
            for line in journal.splitlines()
            if PLUGIN in line and "translations_saved" in line
        ]
        assert len(saved) >= 2
        evidence = (session.data / "sessions" / session.sid / "debug.jsonl").read_text(
            encoding="utf-8"
        )
        assert f"plugin:{PLUGIN}" in evidence


async def test_a_failed_turn_translation_is_retried_from_the_retained_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def erase_output(item: Translation) -> dict[str, str]:
        if item.direction == "en-pt":
            return dict.fromkeys(item.slots, "")
        return _translate(item)

    model = Model(erase_output)
    async with started(tmp_path, model, monkeypatch) as session:
        failed = await session.api.post(
            f"/session/{session.sid}/turn", json={"speech": "Boa noite, amigo."}
        )
        assert failed.status_code == 503, failed.text
        error = _object(failed.json())
        assert (error["error"], error["phase"], error["operation"], error["committed"]) == (
            "engine_transform_failed",
            "output",
            "turn",
            True,
        )
        operation_id = error["operation_id"]
        assert isinstance(operation_id, str) and operation_id
        # The failed output stored nothing; the input translation is kept.
        assert {_object(entry)["boundary"] for entry in session.entries().values()} == {
            "turn-input"
        }

        model.translate = _translate
        turn_calls = [schema for schema in model.schemas if schema != "conversation_translation"]
        retried = await session.api.get(
            f"/session/{session.sid}/presentation/turn", params={"operation_id": operation_id}
        )
        assert retried.status_code == 200, retried.text
        assert str(_object(retried.json())["narration"]).startswith("PT:Ana waves at ")
        # The retry re-presents the retained projection: no turn model call is replayed.
        assert [s for s in model.schemas if s != "conversation_translation"] == turn_calls
        state = _object((await session.api.get(f"/session/{session.sid}/state")).json())
        assert state["revision"] == 1


async def test_an_input_translation_failure_aborts_the_turn_before_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def erase_input(item: Translation) -> dict[str, str]:
        if item.direction == "pt-en":
            return dict.fromkeys(item.slots, " ")
        return _translate(item)

    model = Model(erase_input)
    async with started(tmp_path, model, monkeypatch) as session:
        failed = await session.api.post(
            f"/session/{session.sid}/turn", json={"speech": "Boa noite, amigo."}
        )
        assert failed.status_code == 503, failed.text
        error = _object(failed.json())
        assert (error["phase"], error["operation"], error["committed"]) == ("input", "turn", False)
        assert "narrator_turn" not in model.schemas
        assert session.entries() == {}

        # Required transform: still in place, the next submission is translated again.
        model.translate = _translate
        turned = await session.api.post(
            f"/session/{session.sid}/turn", json={"speech": "Boa noite, amigo."}
        )
        assert turned.status_code == 200, turned.text
        assert "EN:Boa noite, amigo." in model.narrator_bodies[-1]
        state = _object((await session.api.get(f"/session/{session.sid}/state")).json())
        assert state["revision"] == 1


async def test_suggestions_and_openings_are_translated_with_blank_fields_left_blank(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = Model()
    async with started(tmp_path, model, monkeypatch) as session:
        openings = await session.api.post(f"/session/{session.sid}/opening-suggestions")
        assert openings.status_code == 200, openings.text
        suggestions = [str(text) for text in _list(_object(openings.json())["suggestions"])]
        assert len(suggestions) == 3 and all(text.startswith("PT:") for text in suggestions)

        moves = await session.api.post(f"/session/{session.sid}/suggest")
        assert moves.status_code == 200, moves.text
        items = [_object(item) for item in _list(_object(moves.json())["suggestions"])]
        assert len(items) == 3
        for item in items:
            for name in ("speech", "thought", "action"):
                text = str(item[name])
                assert text == "" or text.startswith("PT:"), item
        assert items[0]["speech"] == "PT:Let us sit." and items[0]["thought"] == ""
        assert items[1]["speech"] == ""
        assert all("" not in item.slots.values() for item in model.translations)


async def _history_as(
    session: Session, viewer: ActorId, rows: list[ReaderHistory]
) -> list[ReaderHistory]:
    """The history presentation of an operation whose session load saw `viewer`."""
    # Loaded outside the operation, so the scope's own load wrap does not fix the viewer.
    state = loading.run(session.sid, store=FileStore(session.data)).state
    assert state is not None
    as_viewer = replace(state, control=replace(state.control, controlled_character_id=viewer))
    with entered("history", session_id=session.sid, operation_id=None):
        loaded(session.sid, as_viewer)
        return await boundaries.translate_history(rows)


def _row(content: str) -> ReaderHistory:
    return ReaderHistory(1, "Narrator", None, content, "narration", None, "zone", False)


async def test_the_cache_is_scoped_by_viewer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = Model()
    async with started(tmp_path, model, monkeypatch) as session:
        rows = [_row("The door creaks."), _row(""), _row("The door creaks.")]
        first = await _history_as(session, ActorId("C1"), rows)
        assert [row.content for row in first] == ["PT:The door creaks.", "", "PT:The door creaks."]
        assert len(model.translations) == 1 and len(model.translations[0].slots) == 1
        await _history_as(session, ActorId("C1"), rows)
        assert len(model.translations) == 1
        # Another viewer never reuses this viewer's translations.
        await _history_as(session, ActorId("C2"), rows)
        assert len(model.translations) == 2
        assert len(session.entries()) == 2


async def test_reads_translate_only_the_newest_misses_in_concurrent_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = Model()
    async with started(tmp_path, model, monkeypatch) as session:
        size = CHUNK_CHARS // 4
        rows = [_row(f"{index:03d}" + "x" * (size - 3)) for index in range(60)]
        translated = await _history_as(session, ActorId("C1"), rows)

        skipped = len(rows) - MAX_READ_TRANSLATIONS
        assert [row.content for row in translated[:skipped]] == [
            row.content for row in rows[:skipped]
        ]
        assert all(row.content.startswith("PT:") for row in translated[skipped:])
        # Four texts of a quarter chunk each per call.
        assert [len(item.slots) for item in model.translations] == [4] * 12 + [2]
        assert len(session.entries()) == MAX_READ_TRANSLATIONS

        # A later read fills in the older misses.
        await _history_as(session, ActorId("C1"), rows)
        assert len(session.entries()) == len(rows)


async def test_a_failed_chunk_stores_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_second(item: Translation) -> dict[str, str]:
        if any(text.startswith("001") for text in item.slots.values()):
            return dict.fromkeys(item.slots, "")
        return _translate(item)

    model = Model(fail_second)
    async with started(tmp_path, model, monkeypatch) as session:
        rows = [_row(f"{index:03d}" + "x" * CHUNK_CHARS) for index in range(3)]
        with pytest.raises(ValueError, match="erased a non-empty text"):
            await _history_as(session, ActorId("C1"), rows)
        assert len(model.translations) == 3
        assert session.entries() == {}
