"""`dev.alex-tavern.model` in its compiled workspace: scope + model around the real core.

The model is a mocked transport of the default llama.cpp provider; data lives in a
temporary root. A command (the commands seam, wrapped by scope) stands in for a dependent
plugin's wrapper calling the model inside a session operation.
"""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.model import (
    ModelInputError,
    ModelUnavailableError,
    Request,
    call_json,
)

from backend_frontend.http.server import open_app
from backend_logic.commands.contracts import (
    Command,
    CommandContext,
    CommandName,
    CommandRequest,
    Descriptor,
    Handler,
    LocalizedTerms,
    LocalizedText,
    ResultKind,
)
from backend_logic.commands.execute import run as executing
from backend_logic.commands.execute.contracts import Input as ExecuteInput
from backend_logic.commands.execute.contracts import Submission
from backend_logic.commands.registry import run as registering
from backend_logic.llm.evidence.journal.event.contracts import CommandInput, CommandResult
from backend_logic.plugins.contracts import PluginId
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry

CALLER = PluginId("dev.alex-tavern.model-tests")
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
SCHEMA: dict[str, JsonValue] = {
    "name": "fix_grammar",
    "schema": {
        "type": "object",
        "properties": {"speech": {"type": "string"}},
        "required": ["speech"],
        "additionalProperties": False,
    },
}
MESSAGES: list[JsonValue] = [
    {"role": "system", "content": "Fix grammar only."},
    {"role": "user", "content": "Ana says: hello there"},
]


def _answering(bodies: list[str]) -> Callable[[], httpx.AsyncClient]:
    def handle(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content.decode())
        content = json.dumps({"speech": "Hello there."})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    def factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handle))

    return factory


@asynccontextmanager
async def served(
    data_root: Path, bodies: list[str]
) -> AsyncIterator[tuple[httpx.AsyncClient, dict[str, str]]]:
    async with (
        open_app(data_root=data_root, client_factory=_answering(bodies)) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as api,
    ):
        token = (await api.get("/bootstrap")).json()["access_token"]
        assert isinstance(token, str)
        yield api, {"X-Tavern-Token": token}


async def start(api: httpx.AsyncClient, headers: dict[str, str]) -> str:
    response = await api.post("/session/start", json=START, headers=headers)
    assert response.status_code == 200, response.text
    session_id = response.json()["session_id"]
    assert isinstance(session_id, str)
    return session_id


def _text(value: str) -> LocalizedText:
    return LocalizedText(value, value)


def register(monkeypatch: pytest.MonkeyPatch, handler: Handler) -> None:
    descriptor = Descriptor(
        CommandName("grammar"),
        _text("Grammar"),
        _text("Fix grammar."),
        "pencil",
        LocalizedTerms((), ()),
        LocalizedTerms((), ()),
        (),
        ResultKind("dev.alex-tavern.model-tests/grammar"),
    )

    def registry() -> tuple[Command, ...]:
        return (Command(CALLER, "Tests", "1.0.0", descriptor, handler),)

    monkeypatch.setattr(registering, "run", registry)


def calling(model_request: Request, refusals: list[str]) -> Handler:
    """A command standing in for a dependent plugin's wrapper that calls the model."""

    async def handle(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        try:
            return {"answer": await call_json(model_request, plugin_id=CALLER)}
        except ModelInputError as error:
            refusals.append(error.code)
            return {}

    return handle


def _journal(data_root: Path, relative: str) -> list[dict[str, JsonValue]]:
    path = data_root / relative
    if not path.exists():
        return []
    records: list[dict[str, JsonValue]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        assert isinstance(record, dict)
        records.append(record)
    return records


def _access_events(data_root: Path) -> list[dict[str, JsonValue]]:
    return [
        event
        for event in _journal(data_root, "plugins/events.jsonl")
        if event["plugin_id"] == CALLER
    ]


async def test_a_plugin_call_runs_in_its_operation_with_access_event_and_session_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bodies: list[str] = []
    register(monkeypatch, calling(Request(MESSAGES, SCHEMA, max_tokens=256), []))
    async with served(tmp_path, bodies) as (api, headers):
        session_id = await start(api, headers)
        executed = await api.post(
            f"/session/{session_id}/commands/grammar", json={}, headers=headers
        )

    assert executed.status_code == 200, executed.text
    body = executed.json()
    assert body["result"] == {"answer": {"speech": "Hello there."}}
    operation_id = body["operation_id"]

    (request,) = bodies
    assert json.loads(request)["max_tokens"] == 256
    assert "Ana says: hello there" in request
    assert "Portuguese" in request  # the configured (default) language reached the call

    access = _access_events(tmp_path)
    assert [event["event"] for event in access] == ["permission_access"]
    assert access[0]["details"] == {
        "permission": "model.call",
        "session_id": session_id,
        "turn_number": 1,
        "operation_id": operation_id,
        "max_tokens": 256,
        "schema": "fix_grammar",
    }

    evidence = json.dumps(_journal(tmp_path, f"sessions/{session_id}/debug.jsonl"))
    assert f"plugin:{CALLER}" in evidence


async def test_disabling_the_configured_language_sends_no_language(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bodies: list[str] = []
    register(monkeypatch, calling(Request(MESSAGES, SCHEMA, use_configured_language=False), []))
    async with served(tmp_path, bodies) as (api, headers):
        session_id = await start(api, headers)
        executed = await api.post(
            f"/session/{session_id}/commands/grammar", json={}, headers=headers
        )

    assert executed.status_code == 200, executed.text
    (request,) = bodies
    assert "Portuguese" not in request


@pytest.mark.parametrize(
    ("request_value", "code"),
    [
        (Request(MESSAGES, SCHEMA, max_tokens=0), "budget"),
        (Request(MESSAGES, SCHEMA, max_tokens=True), "budget"),
        (Request([], SCHEMA), "messages"),
        (Request(MESSAGES, {"name": "x"}), "schema"),
    ],
)
async def test_malformed_requests_are_refused_before_the_access_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request_value: Request, code: str
) -> None:
    refusals: list[str] = []
    register(monkeypatch, calling(request_value, refusals))
    bodies: list[str] = []
    async with served(tmp_path, bodies) as (api, headers):
        session_id = await start(api, headers)
        executed = await api.post(
            f"/session/{session_id}/commands/grammar", json={}, headers=headers
        )

    assert executed.status_code == 200, executed.text
    assert refusals == [code]
    assert bodies == []
    assert _access_events(tmp_path) == []


async def test_outside_an_operation_the_call_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ModelInputError) as outside:
        await call_json(Request(MESSAGES, SCHEMA), plugin_id=CALLER)
    assert outside.value.code == "scope"


async def test_an_operation_without_a_serving_runtime_has_no_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with served(tmp_path, []) as (api, headers):
        session_id = await start(api, headers)
    failures: list[str] = []

    async def handle(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        try:
            await call_json(Request(MESSAGES, SCHEMA), plugin_id=CALLER)
        except ModelUnavailableError as error:
            failures.append(str(error))
        return {}

    register(monkeypatch, handle)

    class Log:
        def record(self, entry: CommandInput | CommandResult, /) -> None:
            del entry

    await executing.run(
        ExecuteInput(SessionId(session_id), "grammar", Submission({}, {})),
        store=FileStore(tmp_path),
        locks=LockRegistry(),
        new_operation_id=lambda: "operation",
        log=Log(),
    )

    assert failures == ["plugin model calls need exactly one serving application, found 0"]
    assert _access_events(tmp_path) == []
