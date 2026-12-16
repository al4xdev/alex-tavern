"""Debug-only MCP server for the Roleplay and replay HTTP APIs.

A separate local development process: it never participates in role model calls and
holds no provider configuration or credentials. Every session read/mutation goes through
the running application's HTTP API (the sole owner of sessions, locks, journal and
provider binding); replay cursor tools go to `tools.replay_llm`.
"""

from __future__ import annotations

# ruff: noqa: E402
import sys
from pathlib import Path

# Run as `python tools/<name>.py`: sibling tool modules are importable from the script
# directory; the repository root is added for the application packages.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Literal

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import StrictBool
from tool_evidence import EvidenceError, admit_json

from backend_logic.storage.files import JsonValue

DEFAULT_ROLEPLAY_URL = "http://127.0.0.1:8889"
DEFAULT_REPLAY_URL = "http://127.0.0.1:8888"
DEFAULT_REQUEST_TIMEOUT_SECONDS = 420.0
MAX_READ_LIMIT = 1000
MAX_REPLAY_RUNS = 5
# Mutations are protected by the app's per-process token, obtained from /bootstrap.
ACCESS_TOKEN_HEADER = "X-Tavern-Token"

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)
MUTATING = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=True,
)
DESTRUCTIVE_MUTATION = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=True,
)
CURSOR_MUTATION = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)

type Service = Literal["Roleplay", "Replay"]
type SessionOperation = Literal["suggest", "undo", "compact", "restore_compaction"]


def _object(value: JsonValue, label: str) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise ToolError(f"{label} returned a non-object JSON body")
    return value


def _array(value: JsonValue, label: str) -> list[JsonValue]:
    if not isinstance(value, list):
        raise ToolError(f"{label} returned a non-array JSON body")
    return value


def _matches_call(line: dict[str, JsonValue], agent: str, turn_number: int | None) -> bool:
    """The replay source selector: one dispatched attempt line per physical call."""
    turn = line.get("turn_number")
    return (
        line.get("kind") == "llm_attempt"
        and line.get("phase") == "post_dispatch"
        and line.get("agent") == agent
        and (turn_number is None or (type(turn) is int and turn == turn_number))
        and isinstance(line.get("request"), dict)
    )


class DebugApiClient:
    """Shared HTTP adapter used by MCP tools and the replay CLI."""

    def __init__(
        self,
        roleplay_url: str = DEFAULT_ROLEPLAY_URL,
        replay_url: str = DEFAULT_REPLAY_URL,
        *,
        timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        roleplay_transport: httpx.AsyncBaseTransport | None = None,
        replay_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._roleplay = httpx.AsyncClient(
            base_url=roleplay_url, timeout=timeout, transport=roleplay_transport
        )
        self._replay = httpx.AsyncClient(
            base_url=replay_url, timeout=timeout, transport=replay_transport
        )
        self._token: str | None = None

    async def aclose(self) -> None:
        """Close both shared HTTP clients."""
        await self._roleplay.aclose()
        await self._replay.aclose()

    async def _request(
        self,
        service: Service,
        method: str,
        path: str,
        *,
        payload: JsonValue = None,
        params: dict[str, int] | None = None,
    ) -> JsonValue:
        client = self._roleplay if service == "Roleplay" else self._replay
        headers: dict[str, str] = {}
        if service == "Roleplay" and method != "GET":
            headers[ACCESS_TOKEN_HEADER] = await self._access_token()
        try:
            response = await client.request(
                method,
                path,
                json=payload if method != "GET" else None,
                params=params,
                headers=headers,
            )
        except httpx.TimeoutException as exc:
            raise ToolError(f"{service} request timed out: {method} {path}") from exc
        except httpx.RequestError as exc:
            raise ToolError(f"{service} is unavailable: {exc}") from exc

        if response.is_error:
            try:
                body = admit_json(response.json())
            except ValueError, EvidenceError:
                detail = response.text or response.reason_phrase
            else:
                raw = body.get("detail", body) if isinstance(body, dict) else body
                detail = (
                    raw
                    if isinstance(raw, str)
                    else json.dumps(raw, ensure_ascii=False, sort_keys=True)
                )
            raise ToolError(
                f"{service} returned HTTP {response.status_code} for {method} {path}: {detail}"
            )
        try:
            return admit_json(response.json())
        except (ValueError, EvidenceError) as exc:
            raise ToolError(f"{service} returned invalid JSON for {method} {path}") from exc

    async def _access_token(self) -> str:
        if self._token is None:
            bootstrap = await self._request("Roleplay", "GET", "/bootstrap")
            token = bootstrap.get("access_token") if isinstance(bootstrap, dict) else None
            if not isinstance(token, str) or not token:
                raise ToolError("Roleplay bootstrap returned no local access token")
            self._token = token
        return self._token

    async def enumerate_routes(self) -> list[dict[str, str]]:
        """Return the Roleplay OpenAPI operations in stable path/method order."""
        document = _object(await self._request("Roleplay", "GET", "/openapi.json"), "OpenAPI")
        paths = document.get("paths")
        if not isinstance(paths, dict):
            raise ToolError("Roleplay OpenAPI document has no paths object")
        routes: list[dict[str, str]] = []
        for path, operations in paths.items():
            if not isinstance(operations, dict):
                continue
            for method, operation in operations.items():
                if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                    continue
                details = operation if isinstance(operation, dict) else {}
                summary = details.get("summary", "")
                operation_id = details.get("operationId", "")
                routes.append(
                    {
                        "method": method.upper(),
                        "path": path,
                        "summary": summary if isinstance(summary, str) else "",
                        "operation_id": operation_id if isinstance(operation_id, str) else "",
                    }
                )
        return sorted(routes, key=lambda route: (route["path"], route["method"]))

    async def list_sessions(self) -> list[JsonValue]:
        return _array(await self._request("Roleplay", "GET", "/sessions"), "Sessions")

    async def session_state(self, session_id: str) -> dict[str, JsonValue]:
        """The presented (reader) state; the canonical private state is analysis_state."""
        return _object(
            await self._request("Roleplay", "GET", f"/session/{session_id}/state"), "State"
        )

    async def analysis_state(self, session_id: str) -> dict[str, JsonValue]:
        """Canonical private state document (owner analysis endpoint)."""
        return _object(
            await self._request("Roleplay", "POST", f"/session/{session_id}/analysis_state"),
            "Analysis state",
        )

    async def session_history(self, session_id: str, limit: int = 50) -> JsonValue:
        _validate_limit(limit)
        return await self._request(
            "Roleplay", "GET", f"/session/{session_id}/history", params={"limit": limit}
        )

    async def debug_log(self, session_id: str, limit: int = 200) -> list[JsonValue]:
        _validate_limit(limit)
        return _array(
            await self._request(
                "Roleplay", "GET", f"/session/{session_id}/debug_log", params={"limit": limit}
            ),
            "Debug log",
        )

    async def recorded_calls(
        self, session_id: str, agent: str, turn_number: int | None
    ) -> list[dict[str, JsonValue]]:
        """Matching dispatched attempts from the journal's first page, like replay itself.

        The app's replay refuses a journal over one page (1000 lines); extraction refuses
        it too so an extracted source is always the one execution would select.
        """
        page = _object(
            await self._request(
                "Roleplay",
                "POST",
                f"/session/{session_id}/analysis_debug",
                payload={"offset": 0, "limit": MAX_READ_LIMIT},
            ),
            "Analysis debug",
        )
        if page.get("next_offset") is not None:
            raise ToolError(
                "Replay source exceeds 1000 records; select a bounded experimental session"
            )
        entries = _array(page.get("entries"), "Analysis debug entries")
        return [
            entry
            for entry in entries
            if isinstance(entry, dict) and _matches_call(entry, agent, turn_number)
        ]

    async def start_session(
        self,
        *,
        scenario_name: str | None = None,
        controlled_character_id: str | None = None,
        characters: dict[str, JsonValue] | None = None,
        scene: dict[str, JsonValue] | None = None,
        narrator_directives: str | None = None,
    ) -> dict[str, JsonValue]:
        candidates: dict[str, JsonValue] = {
            "scenario_name": scenario_name,
            "controlled_character_id": controlled_character_id,
            "characters": characters,
            "scene": scene,
            "narrator_directives": narrator_directives,
        }
        payload: dict[str, JsonValue] = {
            key: value for key, value in candidates.items() if value is not None
        }
        return _object(
            await self._request("Roleplay", "POST", "/session/start", payload=payload),
            "Session start",
        )

    async def fork_session(self, session_id: str) -> dict[str, JsonValue]:
        return _object(
            await self._request("Roleplay", "POST", f"/session/{session_id}/fork"), "Fork"
        )

    async def submit_turn(
        self,
        session_id: str,
        *,
        speech: str = "",
        thought: str = "",
        action: str = "",
        force_speaker: str | None = None,
    ) -> dict[str, JsonValue]:
        return _object(
            await self._request(
                "Roleplay",
                "POST",
                f"/session/{session_id}/turn",
                payload={
                    "speech": speech,
                    "thought": thought,
                    "action": action,
                    "force_speaker": force_speaker,
                },
            ),
            "Turn",
        )

    async def replay_call(
        self, session_id: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Dispatch through the running owner, which alone holds the provider binding."""
        return _object(
            await self._request(
                "Roleplay", "POST", f"/session/{session_id}/replay", payload=payload
            ),
            "Replay",
        )

    async def mutate_session(
        self, session_id: str, operation: SessionOperation
    ) -> dict[str, JsonValue]:
        return _object(
            await self._request("Roleplay", "POST", f"/session/{session_id}/{operation}"),
            operation,
        )

    async def replay_status(self) -> dict[str, JsonValue]:
        return _object(await self._request("Replay", "GET", "/replay/status"), "Replay")

    async def reset_replay(self) -> dict[str, JsonValue]:
        return _object(await self._request("Replay", "POST", "/replay/reset"), "Replay")

    async def seek_replay(self, position: int) -> dict[str, JsonValue]:
        if position < 0:
            raise ToolError("Replay position must be zero or greater")
        return _object(await self._request("Replay", "POST", f"/replay/seek/{position}"), "Replay")


def _validate_limit(limit: int) -> None:
    if not 1 <= limit <= MAX_READ_LIMIT:
        raise ToolError(f"limit must be between 1 and {MAX_READ_LIMIT}")


def _require_destructive_confirmation(operation: str, confirm: bool) -> None:
    """Require an explicit boolean confirmation for state-destructive tools."""
    if confirm is not True:
        raise ToolError(
            f"{operation} can change or discard session state; call again with confirm=true"
        )


def create_mcp_server(
    roleplay_url: str = DEFAULT_ROLEPLAY_URL,
    replay_url: str = DEFAULT_REPLAY_URL,
    *,
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
    api: DebugApiClient | None = None,
) -> MCPServer[None]:
    """Build the stdio MCP server and register its debug tools."""
    debug_api = api or DebugApiClient(roleplay_url, replay_url, timeout=request_timeout)

    @asynccontextmanager
    async def lifespan(_: MCPServer[None]) -> AsyncIterator[None]:
        try:
            yield None
        finally:
            await debug_api.aclose()

    server: MCPServer[None] = MCPServer(
        "Alex Tavern Debug",
        instructions=(
            "Local debugging tools for the Roleplay HTTP API and deterministic replay server. "
            "Debug logs may contain private prompts and model responses."
        ),
        lifespan=lifespan,
    )

    @server.tool(annotations=READ_ONLY)
    async def inspect_api_routes() -> list[dict[str, str]]:
        """Enumerate Roleplay HTTP routes from its live OpenAPI document."""
        return await debug_api.enumerate_routes()

    @server.tool(annotations=READ_ONLY)
    async def inspect_sessions() -> list[JsonValue]:
        """List persisted Roleplay sessions and their summary metadata."""
        return await debug_api.list_sessions()

    @server.tool(annotations=READ_ONLY)
    async def inspect_session_state(session_id: str) -> dict[str, JsonValue]:
        """Read the presented live state of one Roleplay session."""
        return await debug_api.session_state(session_id)

    @server.tool(annotations=READ_ONLY)
    async def inspect_session_history(session_id: str, limit: int = 50) -> JsonValue:
        """Read recent history records from a Roleplay session."""
        return await debug_api.session_history(session_id, limit)

    @server.tool(annotations=READ_ONLY)
    async def inspect_debug_log(session_id: str, limit: int = 200) -> list[JsonValue]:
        """Read raw LLM debug records, which may include private prompts and responses."""
        return await debug_api.debug_log(session_id, limit)

    @server.tool(annotations=READ_ONLY)
    async def inspect_replay_status() -> dict[str, JsonValue]:
        """Read the deterministic replay cursor and next-entry metadata."""
        return await debug_api.replay_status()

    @server.tool(annotations=MUTATING)
    async def mutate_start_session(
        scenario_name: str | None = None,
        controlled_character_id: str | None = None,
        characters: dict[str, JsonValue] | None = None,
        scene: dict[str, JsonValue] | None = None,
        narrator_directives: str | None = None,
    ) -> dict[str, JsonValue]:
        """Create a session from a scenario or explicit character and scene data."""
        return await debug_api.start_session(
            scenario_name=scenario_name,
            controlled_character_id=controlled_character_id,
            characters=characters,
            scene=scene,
            narrator_directives=narrator_directives,
        )

    @server.tool(annotations=MUTATING)
    async def mutate_fork_session(session_id: str) -> dict[str, JsonValue]:
        """Create a non-destructive copy of an existing session."""
        return await debug_api.fork_session(session_id)

    @server.tool(annotations=MUTATING)
    async def mutate_submit_turn(
        session_id: str,
        speech: str = "",
        thought: str = "",
        action: str = "",
        force_speaker: str | None = None,
    ) -> dict[str, JsonValue]:
        """Submit the controlled character's input and optionally force the next speaker."""
        return await debug_api.submit_turn(
            session_id, speech=speech, thought=thought, action=action, force_speaker=force_speaker
        )

    @server.tool(annotations=MUTATING)
    async def mutate_request_suggestions(session_id: str) -> dict[str, JsonValue]:
        """Ask the live Roleplay backend for possible moves of the controlled character."""
        return await debug_api.mutate_session(session_id, "suggest")

    @server.tool(annotations=DESTRUCTIVE_MUTATION)
    async def mutate_undo_turn(
        session_id: str, confirm: StrictBool = False
    ) -> dict[str, JsonValue]:
        """Remove the most recent Roleplay turn where the HTTP API supports it."""
        _require_destructive_confirmation("undo", confirm)
        return await debug_api.mutate_session(session_id, "undo")

    @server.tool(annotations=DESTRUCTIVE_MUTATION)
    async def mutate_compact_session(
        session_id: str, confirm: StrictBool = False
    ) -> dict[str, JsonValue]:
        """Summarize older history and retain a recoverable compaction checkpoint."""
        _require_destructive_confirmation("compaction", confirm)
        return await debug_api.mutate_session(session_id, "compact")

    @server.tool(annotations=DESTRUCTIVE_MUTATION)
    async def mutate_restore_compaction(
        session_id: str, confirm: StrictBool = False
    ) -> dict[str, JsonValue]:
        """Restore the latest compaction checkpoint when the backend safety check permits it."""
        _require_destructive_confirmation("compaction restore", confirm)
        return await debug_api.mutate_session(session_id, "restore_compaction")

    @server.tool(annotations=CURSOR_MUTATION)
    async def mutate_reset_replay() -> dict[str, JsonValue]:
        """Reset the replay cursor to its first recorded output."""
        return await debug_api.reset_replay()

    @server.tool(annotations=CURSOR_MUTATION)
    async def mutate_seek_replay(position: int) -> dict[str, JsonValue]:
        """Move the replay cursor to an absolute zero-based position."""
        return await debug_api.seek_replay(position)

    @server.tool(annotations=READ_ONLY)
    async def replay_extract_call(
        session_id: str,
        agent: str,
        turn_number: int | None = None,
        occurrence: int = -1,
    ) -> dict[str, JsonValue]:
        """Extract one recorded LLM call (exact agent name) from a session's journal."""
        matches = await debug_api.recorded_calls(session_id, agent, turn_number)
        if not matches:
            raise ToolError(
                f"no recorded call for agent {agent!r}"
                + (f" at turn {turn_number}" if turn_number is not None else "")
            )
        try:
            line = matches[occurrence]
        except IndexError as exc:
            raise ToolError(
                f"occurrence {occurrence} out of range: {len(matches)} matching call(s)"
            ) from exc
        request = line.get("request")
        details = request if isinstance(request, dict) else {}
        return {
            "agent": line.get("agent"),
            "turn_number": line.get("turn_number"),
            "model": details.get("model"),
            "provider": details.get("provider"),
            "ts": line.get("ts"),
            "request": request,
            "response": line.get("response"),
        }

    @server.tool(annotations=MUTATING)
    async def replay_llm_call(
        session_id: str,
        agent: str,
        turn_number: int | None = None,
        occurrence: int = -1,
        append_to_system: str = "",
        replace_old: str = "",
        replace_new: str = "",
        runs: int = 1,
        max_tokens: int = 0,
        transport: Literal["http", "curl"] = "http",
    ) -> dict[str, JsonValue]:
        """Fire a recorded LLM call at the ACTIVE provider, optionally editing the system prompt.

        Spends real provider tokens. ``append_to_system`` is inserted at the end
        of the instruction body (the validated position for new rules);
        ``replace_old``/``replace_new`` rewrites one existing passage.
        """
        if not 1 <= runs <= MAX_REPLAY_RUNS:
            raise ToolError(f"runs must be between 1 and {MAX_REPLAY_RUNS}")
        # The live backend is the sole owner of the provider binding and credentials.
        return await debug_api.replay_call(
            session_id,
            payload={
                "agent": agent,
                "turn_number": turn_number,
                "occurrence": occurrence,
                "append_to_system": append_to_system,
                "replace_old": replace_old,
                "replace_new": replace_new,
                "runs": runs,
                "max_tokens": max_tokens,
                "transport": transport,
            },
        )

    return server


def _positive_timeout(value: str) -> float:
    try:
        timeout = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("request timeout must be a number") from exc
    if timeout <= 0:
        raise argparse.ArgumentTypeError("request timeout must be greater than zero")
    return timeout


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the local Roleplay debug MCP over stdio.")
    parser.add_argument("--roleplay-url", default=DEFAULT_ROLEPLAY_URL)
    parser.add_argument("--replay-url", default=DEFAULT_REPLAY_URL)
    parser.add_argument(
        "--request-timeout",
        type=_positive_timeout,
        default=DEFAULT_REQUEST_TIMEOUT_SECONDS,
        help="HTTP request timeout in seconds (default: %(default)s)",
    )
    return parser.parse_args(argv)


def main() -> None:
    """Run the debug MCP server over stdio."""
    args = _parse_args()
    roleplay_url: str = args.roleplay_url
    replay_url: str = args.replay_url
    request_timeout: float = args.request_timeout
    create_mcp_server(roleplay_url, replay_url, request_timeout=request_timeout).run(
        transport="stdio"
    )


if __name__ == "__main__":
    main()
