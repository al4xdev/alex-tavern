"""One command under the session lock (source `Runner.execute_command`, runner.py 784-862).

Real catalog, real request admission and the real session codec on disk; the registry seam
is replaced the way a plugin wrap replaces it.
"""

import asyncio
import base64
from dataclasses import replace
from pathlib import Path

import pytest
from test_commands_catalog import descriptor, install, text
from test_compaction_manual import SID, session

from backend_logic.commands.contracts import (
    Command,
    CommandContext,
    CommandError,
    CommandRequest,
    FileInput,
    Handler,
    TextInput,
)
from backend_logic.commands.execute import run as executing
from backend_logic.commands.execute.contracts import Executed, Input, Submission, SubmittedFile
from backend_logic.llm.evidence.journal.event.contracts import CommandInput, CommandResult
from backend_logic.plugins.contracts import PluginId
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.encode import run as state_encoding
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry


class Log:
    def __init__(self) -> None:
        self.entries: list[CommandInput | CommandResult] = []

    def record(self, entry: CommandInput | CommandResult, /) -> None:
        self.entries.append(entry)


class Rig:
    def __init__(self, tmp_path: Path) -> None:
        (tmp_path / "data").mkdir()
        self.store = FileStore(tmp_path / "data")
        self.locks = LockRegistry()
        self.log = Log()
        state = session(SID, turns=10)
        self.store.write_bytes(f"sessions/{SID}/state.json", state_encoding.run(state).data)
        self.state_bytes = self.store.read_bytes(f"sessions/{SID}/state.json")

    async def execute(
        self,
        name: str,
        submission: Submission,
        *,
        session_id: str = SID,
    ) -> Executed:
        return await executing.run(
            Input(SessionId(session_id), name, submission),
            store=self.store,
            locks=self.locks,
            new_operation_id=lambda: "op-1",
            log=self.log,
        )


def submission(
    values: dict[str, str] | None = None, files: dict[str, SubmittedFile] | None = None
) -> Submission:
    return Submission(values or {}, files or {})


def serve(monkeypatch: pytest.MonkeyPatch, handler: Handler) -> None:
    install(
        monkeypatch,
        Command(
            PluginId("dev.example.convert"), "Converter", "1.2.3", descriptor("convert"), handler
        ),
    )


async def test_resolution_precedes_the_session_and_its_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)

    async def never(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        raise AssertionError("unreachable")

    serve(monkeypatch, never)
    async with rig.locks.session(SID):
        # The lock is held elsewhere: an unknown command must not wait for it.
        with pytest.raises(CommandError) as unknown:
            await asyncio.wait_for(rig.execute("missing", submission()), timeout=1)
    assert (unknown.value.code, str(unknown.value)) == (
        "command_not_found",
        "Command /missing is not available.",
    )
    with pytest.raises(CommandError) as absent:
        await rig.execute("convert", submission(), session_id="nobody")
    assert (absent.value.code, str(absent.value)) == (
        "session_not_found",
        "Session nobody was not found.",
    )
    assert rig.log.entries == []


async def test_success_admits_the_request_and_records_only_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    seen: list[tuple[CommandRequest, CommandContext, bool]] = []

    async def handler(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        seen.append((request, context, rig.locks.session(SID).locked()))
        # A detached snapshot: changing it saves nothing.
        context.state.story_summary = "CHANGED BY A COMMAND"
        return {"preset_name": "Lyra", "size": len(request.files["card"].data)}

    serve(monkeypatch, handler)
    card = SubmittedFile("lyra.png", "image/png", base64.b64encode(b"\x89PNG-bytes").decode())

    executed = await rig.execute(
        "convert", submission({"source": "  secret source text  "}, {"card": card})
    )

    request, context, locked = seen[0]
    assert locked
    assert dict(request.values) == {"source": "secret source text"}
    assert request.files["card"].data == b"\x89PNG-bytes"
    assert (request.files["card"].name, request.files["card"].media_type) == (
        "lyra.png",
        "image/png",
    )
    assert (context.session_id, context.turn_number, context.operation_id) == (SID, 11, "op-1")
    assert executed.result == {"preset_name": "Lyra", "size": 10}
    assert (executed.operation_id, executed.command, executed.result_kind) == (
        "op-1",
        "convert",
        "core/character-preset-draft",
    )
    assert (executed.plugin_id, executed.plugin_version) == ("dev.example.convert", "1.2.3")
    assert rig.store.read_bytes(f"sessions/{SID}/state.json") == rig.state_bytes

    recorded_input, recorded_result = rig.log.entries
    assert isinstance(recorded_input, CommandInput)
    assert (recorded_input.turn_number, recorded_input.operation_id) == (11, "op-1")
    assert recorded_input.input == {
        "values": {"source": {"characters": 22}},
        "files": {
            "card": {"name": "lyra.png", "media_type": "image/png", "encoded_characters": 16}
        },
    }
    assert "secret source text" not in repr(recorded_input.input)
    assert recorded_result == CommandResult(
        SessionId(SID),
        11,
        "op-1",
        "convert",
        "dev.example.convert",
        "1.2.3",
        "ok",
        "core/character-preset-draft",
        None,
        None,
    )


@pytest.mark.parametrize(
    ("values", "files", "code", "field"),
    [
        ({"other": "x"}, {}, "unknown_value", None),
        ({}, {"other": SubmittedFile("a", "b", "")}, "unknown_file", None),
        ({}, {"card": SubmittedFile("a", "b", "not base64!")}, "invalid_file", "card"),
        (
            {},
            {"card": SubmittedFile("a", "b", base64.b64encode(b"x" * 4097).decode())},
            "file_too_large",
            "card",
        ),
    ],
)
async def test_invalid_requests_fail_after_the_input_record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    values: dict[str, str],
    files: dict[str, SubmittedFile],
    code: str,
    field: str | None,
) -> None:
    rig = Rig(tmp_path)

    async def never(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        raise AssertionError("unreachable")

    serve(monkeypatch, never)
    with pytest.raises(CommandError) as failure:
        await rig.execute("convert", submission(values, files))

    assert (failure.value.code, failure.value.field) == (code, field)
    recorded_input, recorded_result = rig.log.entries
    assert isinstance(recorded_input, CommandInput)
    assert isinstance(recorded_result, CommandResult)
    assert (recorded_result.status, recorded_result.error_type) == ("error", "CommandError")


async def test_required_inputs_are_enforced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)

    async def never(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        raise AssertionError("unreachable")

    required = replace(
        descriptor("convert"),
        inputs=(
            TextInput("name", True, text("Name"), text("Name")),
            FileInput("card", True, text("Card"), text("Card"), ("image/png",), 10),
        ),
    )
    install(monkeypatch, Command(PluginId("dev.example.convert"), "C", "1.0.0", required, never))

    with pytest.raises(CommandError) as blank:
        await rig.execute("convert", submission({"name": "   "}))
    assert (blank.value.code, blank.value.field, str(blank.value)) == (
        "required",
        "name",
        "This input is required.",
    )
    with pytest.raises(CommandError) as missing_file:
        await rig.execute("convert", submission({"name": "Lyra"}))
    assert (missing_file.value.code, missing_file.value.field, str(missing_file.value)) == (
        "required",
        "card",
        "This file is required.",
    )


async def test_handler_failures_are_recorded_and_propagate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    outcomes: list[BaseException] = []

    async def refuses(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        raise CommandError("unsupported_card", "Unsupported card.", field="card")

    async def crashes(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        raise RuntimeError("boom")

    for handler in (refuses, crashes):
        serve(monkeypatch, handler)
        with pytest.raises((CommandError, RuntimeError)) as failure:
            await rig.execute("convert", submission())
        outcomes.append(failure.value)

    refused, crashed = outcomes
    assert isinstance(refused, CommandError) and refused.field == "card"
    assert isinstance(crashed, RuntimeError) and not isinstance(crashed, CommandError)
    results = [entry for entry in rig.log.entries if isinstance(entry, CommandResult)]
    assert [(entry.status, entry.error_type, entry.error) for entry in results] == [
        ("error", "CommandError", "Unsupported card."),
        ("error", "RuntimeError", "boom"),
    ]


class Untyped:
    """Plugin code this process did not type-check: its result is only known at runtime."""

    def __init__(self, result: object) -> None:
        self.result = result

    async def __call__(
        self, request: CommandRequest, context: CommandContext
    ) -> dict[str, JsonValue]:
        if isinstance(self.result, dict):
            return self.result
        raise AssertionError("fixture results are dictionaries")


async def test_a_handler_result_must_be_a_json_object(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    serve(monkeypatch, Untyped({"blob": b"raw bytes"}))

    with pytest.raises(TypeError):
        await rig.execute("convert", submission())

    result = rig.log.entries[-1]
    assert isinstance(result, CommandResult)
    assert (result.status, result.error_type) == ("error", "TypeError")
