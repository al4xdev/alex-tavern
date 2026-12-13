"""Debug MCP server and replay CLI over the real app (ASGI) with a fake model.

The MCP tools call the app's real routes (including the token-protected mutations and
analysis endpoints); replay execution goes through the app's own replay case.
"""

import json
from dataclasses import replace
from pathlib import Path

import httpx
import mcp_server
import pytest
import replay_call
import replay_llm
from mcp.server.mcpserver.exceptions import ToolError
from tool_evidence import admit_json
from tools_fakes import fake_app, save_scenario

from backend_logic.sessions.diagnostics.replay.hashing import payload_hash
from backend_logic.storage.files import JsonValue

BASE_OPTIONS = replay_call.Options(
    app_url="http://app.invalid",
    session_id="s",
    agent="director",
    turn_number=None,
    occurrence=-1,
    append_to_system="",
    replace_old="",
    replace_new="",
    runs=1,
    max_tokens=0,
    transport="http",
    source_file=None,
    extract_only=True,
    request_timeout=30.0,
    output=None,
)


def _structured(result: object) -> JsonValue:
    content = getattr(result, "structured_content", None)
    assert isinstance(content, dict)
    # Structured tool output is JSON by construction; admit it again at this boundary.
    return admit_json(content.get("result", content))


async def test_mcp_tools_drive_the_real_app(tmp_path: Path) -> None:
    async with fake_app(tmp_path / "data") as app:
        tape = replay_llm.create_app(replay_llm.ReplayTape([]))
        api = mcp_server.DebugApiClient(
            "http://app.invalid",
            "http://replay.invalid",
            roleplay_transport=httpx.ASGITransport(app=app),
            replay_transport=httpx.ASGITransport(app=tape),
        )
        await save_scenario(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://a.invalid"),
            "ana-bruno",
        )
        server = mcp_server.create_mcp_server(api=api)
        routes = _structured(await server.call_tool("inspect_api_routes", {}))
        assert isinstance(routes, list)
        assert {"method": "POST", "path": "/session/{session_id}/replay"} in [
            {"method": route["method"], "path": route["path"]}
            for route in routes
            if isinstance(route, dict)
        ]
        started = _structured(
            await server.call_tool(
                "mutate_start_session",
                {"scenario_name": "ana-bruno", "controlled_character_id": "C1"},
            )
        )
        assert isinstance(started, dict)
        session_id = str(started["session_id"])
        turn = _structured(
            await server.call_tool(
                "mutate_submit_turn",
                {"session_id": session_id, "speech": "Boa noite.", "force_speaker": "C2"},
            )
        )
        assert isinstance(turn, dict) and turn["turn_number"] == 1
        sessions = _structured(await server.call_tool("inspect_sessions", {}))
        assert isinstance(sessions, list) and len(sessions) == 1
        log = _structured(
            await server.call_tool("inspect_debug_log", {"session_id": session_id, "limit": 1000})
        )
        assert isinstance(log, list) and log
        extracted = _structured(
            await server.call_tool(
                "replay_extract_call", {"session_id": session_id, "agent": "director"}
            )
        )
        assert isinstance(extracted, dict) and extracted["turn_number"] == 1
        assert extracted["provider"] == "llama_cpp"
        with pytest.raises(ToolError, match="no recorded call"):
            await server.call_tool(
                "replay_extract_call", {"session_id": session_id, "agent": "nobody"}
            )
        with pytest.raises(ToolError, match="limit must be"):
            await server.call_tool("inspect_debug_log", {"session_id": session_id, "limit": 0})
        for tool in ("mutate_undo_turn", "mutate_compact_session", "mutate_restore_compaction"):
            with pytest.raises(ToolError, match="confirm=true"):
                await server.call_tool(tool, {"session_id": session_id})
        undone = _structured(
            await server.call_tool("mutate_undo_turn", {"session_id": session_id, "confirm": True})
        )
        assert isinstance(undone, dict) and undone["undone"] is True
        status = _structured(await server.call_tool("inspect_replay_status", {}))
        assert isinstance(status, dict) and status["total"] == 0
        with pytest.raises(ToolError, match="zero or greater"):
            await server.call_tool("mutate_seek_replay", {"position": -1})
        with pytest.raises(ToolError, match="runs must be"):
            await server.call_tool(
                "replay_llm_call", {"session_id": session_id, "agent": "director", "runs": 9}
            )
        await api.aclose()


async def test_replay_cli_extracts_then_executes_archive(tmp_path: Path) -> None:
    async with fake_app(tmp_path / "data") as app:

        def api() -> mcp_server.DebugApiClient:
            return mcp_server.DebugApiClient(
                "http://app.invalid", roleplay_transport=httpx.ASGITransport(app=app)
            )

        client = api()
        await save_scenario(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://a.invalid"),
            "ana-bruno",
        )
        started = await client.start_session(
            scenario_name="ana-bruno", controlled_character_id="C1"
        )
        session_id = str(started["session_id"])
        await client.submit_turn(session_id, speech="Boa noite.", force_speaker="C2")

        exported = await replay_call.run(replace(BASE_OPTIONS, session_id=session_id), client)
        record = exported["record"]
        assert isinstance(record, dict)
        request = record["request"]
        assert isinstance(request, dict)
        assert exported["payload_sha256"] == payload_hash(request["body"])
        source = tmp_path / "evidence" / "source.json"
        replay_call._write_evidence(source, json.dumps(exported))
        with pytest.raises(ValueError, match="already exists"):
            replay_call._validate_output(source)
        archived = replay_call.recorded_source(source)
        assert archived["payload_sha256"] == exported["payload_sha256"]

        result = await replay_call.run(
            replace(BASE_OPTIONS, session_id=session_id, extract_only=False, source_file=source),
            client,
        )
        assert result["source_kind"] == "archive"
        assert result["source_payload_sha256"] == exported["payload_sha256"]
        runs = result["runs"]
        assert isinstance(runs, list) and len(runs) == 1

        with pytest.raises(ToolError, match="No matching"):
            await replay_call.run(
                replace(BASE_OPTIONS, session_id=session_id, agent="nobody"), client
            )
        await client.aclose()


def test_replay_cli_arguments_are_guarded(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        replay_call._parse_args(["--session-id", "../x", "--agent", "d", "--extract-only"])
    with pytest.raises(SystemExit):
        replay_call._parse_args(
            ["--session-id", "s", "--agent", "d", "--extract-only", "--runs", "2"]
        )
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid exported replay source file"):
        replay_call.recorded_source(bad)
    options = replay_call._parse_args(
        ["--session-id", "s", "--agent", "director", "--execute", "--runs", "3"]
    )
    assert options.runs == 3 and not options.extract_only
