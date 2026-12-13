"""Replay recorded LLM outputs through a minimal OpenAI-compatible HTTP server.

The tape is the accepted content of every dispatched attempt in a session journal
(format 2), in append order. It serves an isolated development instance whose active
provider is `llama_cpp` pointed at this server; it is not a live provider experiment.
"""

from __future__ import annotations

# ruff: noqa: E402
import sys
from pathlib import Path

# Run as `python tools/<name>.py`: sibling tool modules are importable from the script
# directory; the repository root is added for the application packages.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
import asyncio
import time
from dataclasses import dataclass
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from tool_evidence import (
    EvidenceError,
    admit_json,
    agent_of,
    read_journal,
    recorded_response_format,
    session_files,
    successful_content,
    wire_response_format,
)

from backend_logic.storage.files import JsonValue


class ReplayFixtureError(ValueError):
    """Raised when a replay fixture cannot be parsed safely."""


@dataclass(frozen=True, slots=True)
class ReplayEntry:
    """One accepted LLM output extracted from a session journal."""

    position: int
    agent: str
    turn_number: int | None
    response: str
    response_format_type: str | None


async def load_replay_entries(path: Path) -> list[ReplayEntry]:
    """Load accepted outputs once; failed attempts, events and undispatched phases are skipped."""
    try:
        lines = await read_journal(session_files(path))
    except (OSError, ValueError) as exc:
        raise ReplayFixtureError(f"Cannot read replay journal {path}: {exc}") from exc
    entries: list[ReplayEntry] = []
    for line in lines:
        content = successful_content(line)
        if content is None:
            continue
        turn_number = line.get("turn_number")
        entries.append(
            ReplayEntry(
                position=len(entries),
                agent=agent_of(line) or "unknown",
                turn_number=turn_number if type(turn_number) is int else None,
                response=content,
                response_format_type=recorded_response_format(line),
            )
        )
    return entries


class ReplayTape:
    """Concurrency-safe cursor over immutable replay entries."""

    def __init__(self, entries: list[ReplayEntry], *, strict: bool = True) -> None:
        self._entries = tuple(entries)
        self._cursor = 0
        self._strict = strict
        self._lock = asyncio.Lock()

    async def consume(self, request: JsonValue) -> ReplayEntry:
        """Return and advance past the next compatible entry."""
        incoming_type = wire_response_format(request)
        async with self._lock:
            if self._cursor >= len(self._entries):
                raise HTTPException(
                    status_code=409,
                    detail="Replay fixture exhausted. Reset or seek before requesting more.",
                )
            entry = self._entries[self._cursor]
            if self._strict and entry.response_format_type != incoming_type:
                expected = entry.response_format_type or "plain text"
                received = incoming_type or "plain text"
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Replay mismatch at position {self._cursor}: expected {expected} "
                        f"for {entry.agent} turn {entry.turn_number}, received {received}."
                    ),
                )
            self._cursor += 1
            return entry

    async def seek(self, position: int) -> dict[str, JsonValue]:
        """Move the cursor to an absolute position, including the exhausted position."""
        async with self._lock:
            if position < 0 or position > len(self._entries):
                raise HTTPException(
                    status_code=422,
                    detail=f"Position must be between 0 and {len(self._entries)}.",
                )
            self._cursor = position
            return self._status_unlocked()

    async def reset(self) -> dict[str, JsonValue]:
        """Move the cursor back to the first entry."""
        return await self.seek(0)

    async def status(self) -> dict[str, JsonValue]:
        """Return cursor metadata without exposing recorded response content."""
        async with self._lock:
            return self._status_unlocked()

    def _status_unlocked(self) -> dict[str, JsonValue]:
        total = len(self._entries)
        next_entry = self._entries[self._cursor] if self._cursor < total else None
        return {
            "total": total,
            "cursor": self._cursor,
            "remaining": total - self._cursor,
            "strict": self._strict,
            "next": (
                {
                    "agent": next_entry.agent,
                    "turn_number": next_entry.turn_number,
                    "position": next_entry.position,
                    "response_format_type": next_entry.response_format_type,
                }
                if next_entry is not None
                else None
            ),
        }


def create_app(tape: ReplayTape) -> FastAPI:
    """Build a replay server around one tape instance."""
    app = FastAPI(title="Alex Tavern LLM Replay", version="0.1.0")

    @app.get("/health")
    async def health() -> dict[str, JsonValue]:
        return {"status": "ok", "replay": await tape.status()}

    @app.get("/replay/status")
    async def replay_status() -> dict[str, JsonValue]:
        return await tape.status()

    @app.post("/replay/reset")
    async def replay_reset() -> dict[str, JsonValue]:
        return await tape.reset()

    @app.post("/replay/seek/{position}")
    async def replay_seek(position: int) -> dict[str, JsonValue]:
        return await tape.seek(position)

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> dict[str, JsonValue]:
        try:
            payload = admit_json(await request.json())
        except (ValueError, EvidenceError) as exc:
            raise HTTPException(status_code=400, detail="Request body must be JSON") from exc
        entry = await tape.consume(payload)
        requested_model = payload.get("model") if isinstance(payload, dict) else None
        model = requested_model if isinstance(requested_model, str) else "replay"
        return {
            "id": f"replay-{entry.position}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": entry.response},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "replay": {
                "agent": entry.agent,
                "turn_number": entry.turn_number,
                "position": entry.position,
            },
        }

    return app


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Serve accepted responses from a session debug journal in order."
    )
    parser.add_argument(
        "fixture", type=Path, help="<root>/sessions/<id>/debug.jsonl (or its session directory)"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8888)
    parser.add_argument(
        "--no-strict",
        action="store_true",
        help="Do not compare plain-text versus structured-output request types.",
    )
    return parser.parse_args()


def main() -> None:
    """Load a fixture and run the local replay server."""
    args = _parse_args()
    fixture: Path = args.fixture
    no_strict: bool = args.no_strict
    host: str = args.host
    port: int = args.port
    entries = asyncio.run(load_replay_entries(fixture))
    if not entries:
        raise SystemExit(f"No replayable responses found in {fixture}")
    tape = ReplayTape(entries, strict=not no_strict)
    uvicorn.run(create_app(tape), host=host, port=port)


if __name__ == "__main__":
    main()
