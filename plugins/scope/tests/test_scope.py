"""`dev.alex-tavern.scope` in its compiled workspace: the real wraps around the real core.

Operations run through the real HTTP application (or the wrapped entry runs directly) over a
temporary data root; any model call is refused by the mocked transport. Seams a wrapper of
another plugin would see are replaced the way plugins2 tests replace them (module attribute),
so each capture observes exactly what a dependent plugin's wrapper would observe.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.scope import (
    OperationScope,
    ScopeUnavailableError,
    Slot,
    SlotEmptyError,
    current,
    current_or_none,
)

from backend_frontend.http.server import open_app
from backend_logic.commands.contracts import (
    Command,
    CommandContext,
    CommandName,
    CommandRequest,
    Descriptor,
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
from backend_logic.sessions.reader import read as reading
from backend_logic.sessions.reader.contracts import ReaderHistory, ReaderState
from backend_logic.sessions.reader.history.present import run as presenting_history
from backend_logic.sessions.reader.present import run as presenting_state
from backend_logic.sessions.start.committed import run as start_committed
from backend_logic.sessions.start.contracts import Input as StartInput
from backend_logic.sessions.start.contracts import PresetReader, Setup
from backend_logic.sessions.start.request import run as start_request
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.turn.input.contracts import InputTexts
from backend_logic.sessions.turn.input.transform import run as transforming
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId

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


def _refuse_model(request: httpx.Request) -> httpx.Response:
    return httpx.Response(400, json={"error": "no model call is expected here"})


def _model_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(_refuse_model))


@asynccontextmanager
async def served(data_root: Path) -> AsyncIterator[tuple[httpx.AsyncClient, dict[str, str]]]:
    async with (
        open_app(data_root=data_root, client_factory=_model_client) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as api,
    ):
        bootstrap = await api.get("/bootstrap")
        token = bootstrap.json()["access_token"]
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


def probe(name: str) -> Descriptor:
    return Descriptor(
        CommandName(name),
        _text("Probe"),
        _text("Probe the scope."),
        "eye",
        LocalizedTerms((), ()),
        LocalizedTerms((), ()),
        (),
        ResultKind("dev.alex-tavern.scope-tests/probe"),
    )


def register(monkeypatch: pytest.MonkeyPatch, *commands: Command) -> None:
    def registry() -> tuple[Command, ...]:
        return commands

    monkeypatch.setattr(registering, "run", registry)


async def test_every_wrapped_operation_runs_in_its_own_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, OperationScope | None] = {}
    marker: Slot[str] = Slot("tests.marker")
    original_request = start_request.run

    async def request(
        initial: StartInput,
        *,
        store: FileStore,
        locks: LockRegistry,
        assets: FileStore,
        presets: PresetReader,
    ) -> Setup:
        # Before the draft there is no session id, but the operation (and its slots) exist.
        seen["start.request"] = current_or_none()
        marker.set("set while resolving the start request")
        return await original_request(
            initial, store=store, locks=locks, assets=assets, presets=presets
        )

    async def committed(initial: SessionState) -> None:
        seen["start.committed"] = current()
        assert marker.get() == "set while resolving the start request"

    async def state(initial: ReaderState) -> ReaderState:
        seen["state"] = current()
        return initial

    async def history(initial: list[ReaderHistory]) -> list[ReaderHistory]:
        seen["history"] = current()
        assert not marker.is_set()  # nothing leaks from the start operation
        return initial

    async def transform(initial: InputTexts) -> InputTexts:
        seen["turn.input"] = current()
        raise RuntimeError("stop the turn before any model call")

    async def handler(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        scope = current()
        seen["command"] = scope
        assert (scope.session_id, scope.turn_number, scope.operation_id) == (
            context.session_id,
            context.turn_number,
            context.operation_id,
        )
        return {}

    monkeypatch.setattr(start_request, "run", request)
    monkeypatch.setattr(start_committed, "run", committed)
    monkeypatch.setattr(presenting_state, "run", state)
    monkeypatch.setattr(presenting_history, "run", history)
    monkeypatch.setattr(transforming, "run", transform)
    register(
        monkeypatch,
        Command(PluginId("dev.alex-tavern.scope-tests"), "Tests", "1.0.0", probe("probe"), handler),
    )

    async with served(tmp_path) as (api, headers):
        session_id = await start(api, headers)
        assert (await api.get(f"/session/{session_id}/state")).status_code == 200
        assert (await api.get(f"/session/{session_id}/history")).status_code == 200
        turn = await api.post(
            f"/session/{session_id}/turn", json={"speech": "Hello."}, headers=headers
        )
        executed = await api.post(f"/session/{session_id}/commands/probe", json={}, headers=headers)
        assert current_or_none() is None

    assert turn.status_code == 503 and turn.json()["phase"] == "input"
    assert executed.status_code == 200
    sid, viewer = SessionId(session_id), ActorId("C1")
    assert seen == {
        "start.request": None,
        "start.committed": OperationScope(sid, None, None, "start", viewer),
        "state": OperationScope(sid, 1, None, "state", viewer),
        "history": OperationScope(sid, 1, None, "history", viewer),
        "turn.input": OperationScope(sid, 1, None, "turn", viewer),
        "command": OperationScope(sid, 1, executed.json()["operation_id"], "command", viewer),
    }


async def test_a_setup_that_changes_control_presents_for_the_new_viewer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[OperationScope] = []

    async def state(initial: ReaderState) -> ReaderState:
        seen.append(current())
        return initial

    monkeypatch.setattr(presenting_state, "run", state)
    async with served(tmp_path) as (api, headers):
        session_id = await start(api, headers)
        revision = (await api.get(f"/session/{session_id}/state")).json()["revision"]
        changed = await api.put(
            f"/session/{session_id}/setup",
            json={**START, "controlled_character_id": "C2", "expected_revision": revision},
            headers=headers,
        )

    assert changed.status_code == 200, changed.text
    # The start response and the explicit read both present state for the first viewer.
    assert [(scope.kind, scope.viewer) for scope in seen] == [
        ("state", "C1"),
        ("state", "C1"),
        ("setup", "C2"),
    ]


async def test_nested_operations_restore_the_outer_scope_and_keep_slots_apart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with served(tmp_path / "data") as (api, headers):
        outer_id = await start(api, headers)
        inner_id = await start(api, headers)
    store, locks = FileStore(tmp_path / "data"), LockRegistry()
    marker: Slot[str] = Slot("tests.nesting")
    seen: list[tuple[str, OperationScope, bool]] = []

    async def state(initial: ReaderState) -> ReaderState:
        seen.append(("inner", current(), marker.is_set()))
        marker.set("inner value")
        return initial

    async def handler(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        marker.set("outer value")
        await reading.run.run(SessionId(inner_id), store=store, locks=locks)
        seen.append(("outer", current(), marker.get() == "outer value"))
        return {}

    monkeypatch.setattr(presenting_state, "run", state)
    register(
        monkeypatch,
        Command(PluginId("dev.alex-tavern.scope-tests"), "Tests", "1.0.0", probe("probe"), handler),
    )

    class Log:
        def record(self, entry: CommandInput | CommandResult, /) -> None:
            del entry

    executed = await executing.run(
        ExecuteInput(SessionId(outer_id), "probe", Submission({}, {})),
        store=store,
        locks=locks,
        new_operation_id=lambda: "outer-operation",
        log=Log(),
    )

    assert executed.operation_id == "outer-operation"
    (inner_kind, inner, inner_saw_outer), (outer_kind, outer, outer_kept) = seen
    assert (inner_kind, inner.kind, inner.session_id, inner.operation_id) == (
        "inner",
        "state",
        inner_id,
        None,
    )
    assert not inner_saw_outer
    assert (outer_kind, outer.kind, outer.session_id, outer.operation_id) == (
        "outer",
        "command",
        outer_id,
        "outer-operation",
    )
    assert outer_kept
    assert current_or_none() is None
    with pytest.raises(ScopeUnavailableError):
        marker.is_set()
    with pytest.raises(ScopeUnavailableError):
        current()


async def test_slot_values_end_with_their_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    counter: Slot[int] = Slot("tests.counter")
    observed: list[int] = []

    async def handler(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        with pytest.raises(SlotEmptyError):
            counter.get()
        counter.set(1)
        counter.set(counter.get() + 1)
        observed.append(counter.get())
        counter.clear()
        assert not counter.is_set()
        counter.set(7)
        return {}

    register(
        monkeypatch,
        Command(PluginId("dev.alex-tavern.scope-tests"), "Tests", "1.0.0", probe("probe"), handler),
    )
    async with served(tmp_path) as (api, headers):
        session_id = await start(api, headers)
        for _ in range(2):
            response = await api.post(
                f"/session/{session_id}/commands/probe", json={}, headers=headers
            )
            assert response.status_code == 200

    assert observed == [2, 2]
