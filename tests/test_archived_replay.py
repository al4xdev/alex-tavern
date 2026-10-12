"""Explicit archived replay mechanics: mocks and temporary files, never live calls."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.llm import replay
from src.models import SESSION_SCHEMA_VERSION
from src.store import sessions
from src.store.locks import session_lock
from src.store.sessions import IncompatibleSessionError, SessionNotFoundError
from tools import replay_call

AGENT = "plugin:fixture.translator"
AUDIT_SESSION = "audit-session"
ORIGIN_SESSION = "original-session"
PROVIDER = "archived_fixture"
MODEL = "fixture-model"
API_BASE = "https://provider.example.test/v1"
SCHEMA = {
    "name": "translation",
    "schema": {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
        "additionalProperties": False,
    },
}


def make_record(session_id: str = ORIGIN_SESSION) -> dict[str, Any]:
    messages = [
        {"role": "developer", "content": "Preserved production instruction."},
        {"role": "user", "content": "Synthetic source text."},
    ]
    payload = {
        "model": MODEL,
        "input": deepcopy(messages),
        "store": False,
        "stream": True,
        "text": {
            "format": {
                "type": "json_schema",
                "name": SCHEMA["name"],
                "schema": deepcopy(SCHEMA["schema"]),
                "strict": True,
            }
        },
        "production_only": {"ordering": ["first", "second"]},
    }
    return {
        "session_id": session_id,
        "agent": AGENT,
        "turn_number": 3,
        "provider": PROVIDER,
        "model": MODEL,
        "request": {
            "payload": payload,
            "messages": messages,
            "response_format": {"type": "json_schema", "json_schema": deepcopy(SCHEMA)},
            "max_tokens": 2048,
            "provider_options": {
                "api_base": API_BASE,
                "thinking_enabled": False,
                "output_budget_supported": any(
                    key in payload for key in ("max_tokens", "max_output_tokens")
                ),
            },
        },
    }


def archived(record: dict[str, Any]) -> replay.ArchivedReplaySource:
    return replay.ArchivedReplaySource(
        **deepcopy(record),
        payload_sha256=replay.payload_hash(record["request"]["payload"]),
    )


@pytest.fixture
def owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    record = make_record()
    world = {"session_id": AUDIT_SESSION, "revision": 7, "history": ["synthetic history"]}
    baseline = deepcopy(world)
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(world), encoding="utf-8")
    loaded_sessions = []
    log_reads = []
    chats = []
    credential_resolutions = []

    class Adapter:
        def validate_api_base(self, value):
            if value != API_BASE:
                raise ValueError("Untrusted fixture endpoint")

        async def resolve_credentials(self, *args, **kwargs):
            credential_resolutions.append((args, kwargs))
            pytest.fail("Credential resolution must not run in these isolated tests")

    def load(session_id):
        assert session_lock(session_id).locked()
        loaded_sessions.append(session_id)
        return world

    def read_logs(session_id, offset, limit):
        log_reads.append((session_id, offset, limit))
        return {"entries": [make_record(AUDIT_SESSION)], "next_offset": None}

    async def chat(client, messages, **kwargs):
        assert session_lock(kwargs["session_id"]).locked()
        chats.append((client, deepcopy(messages), deepcopy(kwargs)))
        return '{"text":"confirmed"}'

    monkeypatch.setattr(replay, "load_game", load)
    monkeypatch.setattr(replay, "read_entries_page", read_logs)
    monkeypatch.setattr(replay, "get_provider_adapter", lambda provider: Adapter())
    monkeypatch.setattr(replay, "chat_completion", chat)
    runtime = SimpleNamespace(
        server_config={"provider": PROVIDER, "model": MODEL, "api_base": API_BASE},
        llm_client=object(),
    )
    return SimpleNamespace(
        record=record,
        runtime=runtime,
        world=world,
        baseline=baseline,
        state_path=state_path,
        baseline_bytes=state_path.read_bytes(),
        loaded_sessions=loaded_sessions,
        log_reads=log_reads,
        chats=chats,
        credential_resolutions=credential_resolutions,
    )


def request_for(source=None, **changes):
    values = {"agent": AGENT, "turn_number": 3, "transport": "curl", "recorded_source": source}
    values.update(changes)
    return replay.ReplayCallRequest(**values)


def assert_world_unchanged(owner):
    assert owner.world == owner.baseline
    assert owner.state_path.read_bytes() == owner.baseline_bytes
    assert not session_lock(AUDIT_SESSION).locked()


@pytest.mark.asyncio
async def test_no_archive_keeps_explicit_log_replay(owner):
    result = await replay.replay_recorded_call(owner.runtime, AUDIT_SESSION, request_for())
    assert owner.log_reads == [(AUDIT_SESSION, 0, 1000)]
    assert result["source_kind"] == "log"
    assert result["source_session_id"] == AUDIT_SESSION
    assert result["source_payload_sha256"] == replay.payload_hash(
        owner.record["request"]["payload"]
    )
    assert len(owner.chats) == 1
    assert_world_unchanged(owner)


@pytest.mark.asyncio
async def test_archive_preserves_payload_schema_and_origin_without_log_reads(owner, monkeypatch):
    def forbidden_logs(*args, **kwargs):
        pytest.fail("Explicit archive must never read or fall back to session logs")

    monkeypatch.setattr(replay, "read_entries_page", forbidden_logs)
    source = archived(owner.record)
    source_before = source.model_dump()
    result = await replay.replay_recorded_call(owner.runtime, AUDIT_SESSION, request_for(source))
    assert owner.loaded_sessions == [AUDIT_SESSION]
    assert result["source_kind"] == "archive"
    assert result["source_session_id"] == ORIGIN_SESSION
    assert result["agent"] == AGENT and result["turn_number"] == 3
    assert result["recorded_model"] == result["active_model"] == MODEL
    assert result["source_payload_sha256"] == result["payload_sha256"] == source.payload_sha256
    assert json.loads(result["runs"][0]["content"]) == {"text": "confirmed"}
    assert len(owner.chats) == 1
    _, messages, call = owner.chats[0]
    assert messages == owner.record["request"]["messages"]
    assert call["_prepared_request"].payload == owner.record["request"]["payload"]
    assert call["_prepared_request"].response_format == owner.record["request"]["response_format"]
    assert call["json_schema"] == SCHEMA
    assert call["session_id"] == AUDIT_SESSION
    assert call["turn_number"] == 3 and call["agent"] == "curl-replay:" + AGENT
    assert ORIGIN_SESSION not in json.dumps(messages)
    assert source.model_dump() == source_before
    assert_world_unchanged(owner)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault",
    [
        "hash",
        "agent",
        "turn",
        "model",
        "provider",
        "endpoint",
        "payload_model",
        "request_turn",
        "occurrence",
        "payload",
        "max_tokens",
        "messages",
        "response_format",
        "provider_options",
    ],
)
async def test_bad_archive_fails_before_chat_credentials_and_log_fallback(
    owner, monkeypatch, fault
):
    source = archived(owner.record).model_dump()
    changes = {}
    if fault == "hash":
        source["payload_sha256"] = "0" * 64
    elif fault == "agent":
        source["agent"] = "other-agent"
    elif fault == "turn":
        source["turn_number"] = 4
    elif fault == "model":
        source["model"] = "other-model"
    elif fault == "provider":
        source["provider"] = "other-provider"
    elif fault == "endpoint":
        source["request"]["provider_options"]["api_base"] = "https://attacker.example/v1"
    elif fault == "payload_model":
        source["request"]["payload"]["model"] = "other-model"
        source["payload_sha256"] = replay.payload_hash(source["request"]["payload"])
    elif fault == "request_turn":
        changes["turn_number"] = 4
    elif fault == "occurrence":
        changes["occurrence"] = 0
    elif fault == "payload":
        source["request"].pop("payload")
    elif fault == "max_tokens":
        source["request"]["max_tokens"] = 0
    elif fault == "messages":
        source["request"]["messages"] = {"role": "developer"}
    elif fault == "response_format":
        source["request"]["response_format"] = []
    elif fault == "provider_options":
        source["request"].pop("provider_options")

    def forbidden_logs(*args, **kwargs):
        pytest.fail("Invalid supplied archive must not select current logs")

    monkeypatch.setattr(replay, "read_entries_page", forbidden_logs)
    with pytest.raises(ValueError):
        await replay.replay_recorded_call(
            owner.runtime,
            AUDIT_SESSION,
            request_for(replay.ArchivedReplaySource(**source), **changes),
        )
    assert owner.chats == owner.credential_resolutions == []
    assert_world_unchanged(owner)


@pytest.mark.asyncio
async def test_matching_archive_and_active_endpoint_still_enforce_adapter_policy(owner):
    record = deepcopy(owner.record)
    record["request"]["provider_options"]["api_base"] = "https://attacker.example/v1"
    owner.runtime.server_config["api_base"] = "https://attacker.example/v1"
    with pytest.raises(ValueError, match="Untrusted"):
        await replay.replay_recorded_call(
            owner.runtime, AUDIT_SESSION, request_for(archived(record))
        )
    assert owner.chats == owner.credential_resolutions == []
    assert_world_unchanged(owner)


@pytest.mark.asyncio
@pytest.mark.parametrize("use_archive", [False, True])
@pytest.mark.parametrize("session_failure", ["missing", "incompatible"])
async def test_target_session_existence_and_compatibility_required(
    owner, monkeypatch, use_archive, session_failure
):
    def load(session_id):
        assert session_lock(session_id).locked()
        if session_failure == "missing":
            return None
        raise IncompatibleSessionError(session_id, SESSION_SCHEMA_VERSION - 1)

    monkeypatch.setattr(replay, "load_game", load)
    source = archived(owner.record) if use_archive else None
    error = SessionNotFoundError if session_failure == "missing" else IncompatibleSessionError
    with pytest.raises(error):
        await replay.replay_recorded_call(owner.runtime, AUDIT_SESSION, request_for(source))
    assert owner.log_reads == owner.chats == owner.credential_resolutions == []
    assert_world_unchanged(owner)


def exported_file(tmp_path):
    record = make_record()
    record["response"] = "not part of replay input"
    record["error"] = "not part of replay input"
    record["diagnostic_only"] = "not part of replay input"
    value = {
        "record": record,
        "payload_sha256": replay.payload_hash(record["request"]["payload"]),
        "schema_sha256": "a" * 64,
    }
    path = tmp_path / "source.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path, value


@pytest.mark.asyncio
@pytest.mark.parametrize("session_failure", ["missing", "incompatible"])
async def test_archive_cannot_bypass_real_temp_session_loader(
    owner, tmp_path, monkeypatch, session_failure
):
    root = tmp_path / "runtime-sessions"
    state = root / AUDIT_SESSION / "state.json"
    before = None
    if session_failure == "incompatible":
        state.parent.mkdir(parents=True)
        state.write_text(
            json.dumps({"schema_version": SESSION_SCHEMA_VERSION - 1}),
            encoding="utf-8",
        )
        before = state.read_bytes()
    monkeypatch.setattr(sessions, "SESSIONS_DIR", root)
    monkeypatch.setattr(replay, "load_game", sessions.load_game)
    error = SessionNotFoundError if session_failure == "missing" else IncompatibleSessionError
    with pytest.raises(error):
        await replay.replay_recorded_call(
            owner.runtime, AUDIT_SESSION, request_for(archived(owner.record))
        )
    assert owner.log_reads == owner.chats == owner.credential_resolutions == []
    if before is None:
        assert not state.exists()
    else:
        assert state.read_bytes() == before
    assert_world_unchanged(owner)


@pytest.mark.asyncio
async def test_failed_archived_dispatch_does_not_mutate_world(owner, monkeypatch):
    async def failing_chat(*args, **kwargs):
        assert session_lock(AUDIT_SESSION).locked()
        raise ValueError("synthetic provider failure")

    monkeypatch.setattr(replay, "chat_completion", failing_chat)
    with pytest.raises(ValueError, match="Replay provider call failed"):
        await replay.replay_recorded_call(
            owner.runtime, AUDIT_SESSION, request_for(archived(owner.record))
        )
    assert owner.log_reads == []
    assert_world_unchanged(owner)


def cli_args(*extra):
    return [
        "--session-id",
        AUDIT_SESSION,
        "--agent",
        AGENT,
        "--turn-number",
        "3",
        "--execute",
        *extra,
    ]


class FakeApi:
    def __init__(self):
        self.replays = []

    async def replay_call(self, session_id, body):
        self.replays.append((session_id, deepcopy(body)))
        return {"mock": "confirmed"}

    async def debug_log(self, *args):
        pytest.fail("CLI execution must not perform an implicit log extraction")


@pytest.mark.asyncio
async def test_cli_source_file_sends_only_typed_archived_record(owner, tmp_path):
    path, exported = exported_file(tmp_path)
    args = replay_call._parse_args(cli_args("--source-file", str(path)))
    api = FakeApi()
    result = await replay_call.run(args, api=api)
    assert result == {"mock": "confirmed"}
    assert len(api.replays) == 1
    session_id, body = api.replays[0]
    assert session_id == AUDIT_SESSION
    source = body["recorded_source"]
    assert set(source) == {
        "session_id",
        "agent",
        "turn_number",
        "provider",
        "model",
        "request",
        "payload_sha256",
    }
    assert source["session_id"] == ORIGIN_SESSION
    assert source["request"] == exported["record"]["request"]
    assert source["payload_sha256"] == exported["payload_sha256"]
    assert_world_unchanged(owner)


@pytest.mark.asyncio
async def test_cli_archive_excludes_unknown_headers_config_and_option_secrets(tmp_path):
    path, exported = exported_file(tmp_path)
    expected_request = deepcopy(exported["record"]["request"])
    source_request = exported["record"]["request"]
    source_request["headers"] = {"Authorization": "Bearer HEADER-SENTINEL"}
    source_request["config"] = {"access_token": "CONFIG-SENTINEL"}
    source_request["provider_options"].update(
        api_key="OPTION-SENTINEL",
        headers={"Authorization": "Bearer OPTION-SENTINEL"},
        provider_config={"access_token": "OPTION-SENTINEL"},
    )
    exported["record"]["access_token"] = "TOP-SENTINEL"
    path.write_text(json.dumps(exported), encoding="utf-8")
    args = replay_call._parse_args(cli_args("--source-file", str(path)))
    api = FakeApi()
    await replay_call.run(args, api=api)
    body = api.replays[0][1]
    assert body["recorded_source"]["request"] == expected_request
    assert set(body["recorded_source"]["request"]["provider_options"]) == {
        "api_base",
        "thinking_enabled",
        "output_budget_supported",
    }
    serialized = json.dumps(body)
    for sentinel in ("HEADER-SENTINEL", "CONFIG-SENTINEL", "OPTION-SENTINEL", "TOP-SENTINEL"):
        assert sentinel not in serialized


@pytest.mark.asyncio
async def test_cli_source_selection_is_explicit_even_with_source_file_in_cwd(tmp_path, monkeypatch):
    exported_file(tmp_path)
    monkeypatch.chdir(tmp_path)
    args = replay_call._parse_args(cli_args())
    api = FakeApi()
    await replay_call.run(args, api=api)
    assert api.replays[0][1]["recorded_source"] is None


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "json",
        "utf8",
        "not_object",
        "record_missing",
        "request_missing",
        "hash_missing",
        "hash_format",
        "agent_type",
    ],
)
def test_cli_invalid_archive_rejected_safely_before_api(tmp_path, monkeypatch, capsys, fault):
    path, value = exported_file(tmp_path)
    if fault == "missing":
        path = tmp_path / "missing.json"
    elif fault == "json":
        path.write_text("RAW-SECRET-SENTINEL invalid JSON", encoding="utf-8")
    elif fault == "utf8":
        path.write_bytes(b"\xffRAW-SECRET-SENTINEL")
    elif fault == "not_object":
        path.write_text("[]", encoding="utf-8")
    else:
        if fault == "record_missing":
            value.pop("record")
        elif fault == "request_missing":
            value["record"].pop("request")
        elif fault == "hash_missing":
            value.pop("payload_sha256")
        elif fault == "hash_format":
            value["payload_sha256"] = "RAW-SECRET-SENTINEL"
        elif fault == "agent_type":
            value["record"]["agent"] = {"secret": "RAW-SECRET-SENTINEL"}
        path.write_text(json.dumps(value), encoding="utf-8")

    def forbidden_api(*args, **kwargs):
        pytest.fail("Invalid archive must be rejected before API construction")

    monkeypatch.setattr(replay_call, "DebugApiClient", forbidden_api)
    with pytest.raises(SystemExit) as error:
        replay_call.main(cli_args("--source-file", str(path)))
    assert error.value.code == 2
    output = capsys.readouterr()
    assert "Invalid exported replay source" in output.err
    assert "RAW-SECRET-SENTINEL" not in output.err + output.out
    assert "Traceback" not in output.err


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["json", "typed_metadata"])
async def test_cli_archive_changed_after_parse_fails_safely_before_api(
    tmp_path, monkeypatch, fault
):
    path, exported = exported_file(tmp_path)
    args = replay_call._parse_args(cli_args("--source-file", str(path)))
    if fault == "json":
        path.write_text("RAW-SECRET-SENTINEL invalid JSON", encoding="utf-8")
    else:
        exported["payload_sha256"] = "RAW-SECRET-SENTINEL"
        path.write_text(json.dumps(exported), encoding="utf-8")

    def forbidden_api(*args, **kwargs):
        pytest.fail("Changed invalid archive must be rejected before API construction")

    monkeypatch.setattr(replay_call, "DebugApiClient", forbidden_api)
    with pytest.raises(ValueError) as error:
        await replay_call.run(args)
    assert str(error.value) == "Invalid exported replay source file"
    assert "RAW-SECRET-SENTINEL" not in str(error.value)


def test_cli_archive_requires_current_budget_evidence(tmp_path, capsys):
    path, exported = exported_file(tmp_path)
    exported["record"]["request"]["provider_options"].pop("output_budget_supported")
    path.write_text(json.dumps(exported), encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        replay_call._parse_args(cli_args("--source-file", str(path)))
    assert error.value.code == 2
    assert "Invalid exported replay source file" in capsys.readouterr().err


def test_cli_archive_disallowed_in_extract_only_mode(tmp_path):
    path, _ = exported_file(tmp_path)
    with pytest.raises(SystemExit):
        replay_call._parse_args(
            [
                "--session-id",
                AUDIT_SESSION,
                "--agent",
                AGENT,
                "--extract-only",
                "--source-file",
                str(path),
            ]
        )


def test_cli_never_opens_runtime_files_as_archived_sources(tmp_path, monkeypatch, capsys):
    runtime = tmp_path / "runtime"
    monkeypatch.setattr(replay_call, "DATA_DIR", runtime)

    def forbidden_read(*args, **kwargs):
        raise AssertionError("Runtime files must not be opened as evidence")

    monkeypatch.setattr(Path, "read_text", forbidden_read)
    with pytest.raises(SystemExit) as error:
        replay_call._parse_args(
            cli_args("--source-file", str(runtime / "plugins" / "oauth.json"))
        )
    assert error.value.code == 2
    assert "Invalid exported replay source file" in capsys.readouterr().err
