"""`dev.alex-tavern.grammar-tools` in its compiled workspace: scope + model + this plugin.

The real application serves over a temporary data root; the model is a mocked transport of
the default provider. Input resolution (`sessions.turn.input.resolve`, the real core
segment that calls the wrapped `transform` seam) runs inside a turn operation of the scope
plugin, after the operation's own load of the session, exactly where a turn calls it.
"""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.scope.operation import entered

from backend_frontend.http.server import open_app
from backend_logic.conversation.contracts import BoundaryError
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.load import run as loading
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.input.contracts import (
    EffectiveObservation,
    InputTexts,
    ResolvedInput,
    Submission,
    SubmittedObservation,
)
from backend_logic.sessions.turn.input.resolve import run as resolving
from backend_logic.sessions.turn.input.resolve.contracts import Input as ResolveInput
from backend_logic.storage.files import FileStore, JsonValue

PLUGIN = "dev.alex-tavern.grammar-tools"
START: dict[str, JsonValue] = {
    "characters": {
        "C1": {"mind": {"name": "Ana", "personality": "observant"}, "body": {"name": "Ana"}},
        "C2": {"mind": {"name": "Bruno", "personality": "guarded"}, "body": {"name": "Bruno"}},
    },
    "scene": {
        "location": "A harbour tavern",
        "time_of_day": "evening",
        "present_characters": ["C1", "C2", "Player"],
    },
    "controlled_character_id": "C1",
}


def _fix(text: str) -> str:
    """The mocked model's 'grammar': capitalize and close the sentence."""
    stripped = text.strip()
    if not stripped:
        return text
    fixed = stripped[0].upper() + stripped[1:]
    return fixed if fixed.endswith((".", "!", "?")) else fixed + "."


def _object(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return {str(key): item for key, item in value.items()}


def _schema_name(body: str) -> object:
    response_format = _object(_object(json.loads(body))["response_format"])
    return _object(response_format["json_schema"])["name"]


def _user_fields(body: str) -> dict[str, str]:
    """The JSON object the last user message carries (the fields sent for correction)."""
    messages = _object(json.loads(body))["messages"]
    assert isinstance(messages, list)
    users = [_object(message) for message in messages if _object(message)["role"] == "user"]
    content = users[-1]["content"]
    assert isinstance(content, str)
    fields = _object(json.loads(content))
    return {name: value for name, value in fields.items() if isinstance(value, str)}


@dataclass
class Model:
    """Records each request body; answers the grammar schema through `answer`."""

    answer: Callable[[dict[str, str]], dict[str, str]]
    bodies: list[str] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        self.bodies.append(body)
        assert _schema_name(body) == "grammar_cleanup"
        content = json.dumps(self.answer(_user_fields(body)), ensure_ascii=False)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    def factory(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))


@dataclass
class Observer:
    submitted_texts: list[SubmittedObservation] = field(default_factory=list)
    effective_texts: list[EffectiveObservation] = field(default_factory=list)

    def submitted(self, initial: SubmittedObservation) -> None:
        self.submitted_texts.append(initial)

    def effective(self, initial: EffectiveObservation) -> None:
        self.effective_texts.append(initial)


@asynccontextmanager
async def started(data_root: Path, model: Model) -> AsyncIterator[SessionId]:
    async with (
        open_app(data_root=data_root, client_factory=model.factory) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as api,
    ):
        token = (await api.get("/bootstrap")).json()["access_token"]
        response = await api.post("/session/start", json=START, headers={"X-Tavern-Token": token})
        assert response.status_code == 200, response.text
        yield SessionId(response.json()["session_id"])


async def resolve_in_turn(
    data_root: Path, session_id: SessionId, texts: InputTexts
) -> ResolvedInput:
    """Where a turn resolves its input: inside the turn operation, after its locked load."""
    with entered("turn", session_id=session_id, operation_id=None):
        state = loading.run(session_id, store=FileStore(data_root)).state
        assert state is not None
        checked = checking.run(Submission(texts, None, False, None, None))
        return await resolving.run(
            ResolveInput(state, state.history.current_turn_number + 1, checked),
            observer=Observer(),
        )


def _journal(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [_object(json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines()]


async def test_speech_thought_and_action_are_corrected_in_one_call_and_event_is_untouched(
    tmp_path: Path,
) -> None:
    model = Model(lambda fields: {name: _fix(value) for name, value in fields.items()})
    submitted = InputTexts("ola, bruno", "ele parece cansado", "", "a porta range")
    async with started(tmp_path, model) as session_id:
        resolved = await resolve_in_turn(tmp_path, session_id, submitted)

    assert resolved.texts == InputTexts("Ola, bruno.", "Ele parece cansado.", "", "a porta range")
    assert resolved.transformed_fields == ("speech", "thought")

    (body,) = model.bodies
    assert _user_fields(body) == {
        "speech": "ola, bruno",
        "thought": "ele parece cansado",
        "action": "",
    }
    sent = body.lower()
    # The configured language is not added, and nothing names a person behind the text.
    assert "portuguese" not in sent
    for marker in ("player", "operator", "user,", "c1", "controlled"):
        assert marker not in sent

    access = [
        event
        for event in _journal(tmp_path / "plugins" / "events.jsonl")
        if event["plugin_id"] == PLUGIN
    ]
    assert [event["event"] for event in access] == ["permission_access"]
    details = access[0]["details"]
    assert isinstance(details, dict)
    assert details["schema"] == "grammar_cleanup"
    assert details["turn_number"] == 1
    evidence = (tmp_path / "sessions" / session_id / "debug.jsonl").read_text(encoding="utf-8")
    assert f"plugin:{PLUGIN}" in evidence


async def test_nothing_to_correct_makes_no_model_call(tmp_path: Path) -> None:
    model = Model(lambda fields: fields)
    submitted = InputTexts("", "  ", "", "Um trovao ecoa.")
    async with started(tmp_path, model) as session_id:
        resolved = await resolve_in_turn(tmp_path, session_id, submitted)

    assert resolved.texts == submitted
    assert resolved.transformed_fields == ()
    assert model.bodies == []


@pytest.mark.parametrize(
    ("answer", "cause"),
    [
        # Populating an empty field would change the routing decided from the submission.
        (lambda fields: {**fields, "action": "Ana ergue o copo."}, "populated empty field action"),
        (lambda fields: {**fields, "speech": "  "}, "erased non-empty field speech"),
    ],
)
async def test_an_emptiness_violation_aborts_the_input_before_commit(
    tmp_path: Path, answer: Callable[[dict[str, str]], dict[str, str]], cause: str
) -> None:
    model = Model(answer)
    async with started(tmp_path, model) as session_id:
        with pytest.raises(BoundaryError) as failed:
            await resolve_in_turn(tmp_path, session_id, InputTexts("ola", "", "", ""))
        # Required transform: it stays in place, the next input is corrected again.
        model.answer = lambda fields: {name: _fix(value) for name, value in fields.items()}
        resolved = await resolve_in_turn(tmp_path, session_id, InputTexts("ola", "", "", ""))

    assert (failed.value.phase, failed.value.operation, failed.value.committed) == (
        "input",
        "turn",
        False,
    )
    assert cause in str(failed.value.__cause__)
    assert resolved.texts.speech == "Ola."
    assert len(model.bodies) == 2
