"""Owner diagnostics routes: replay, analysis_state, analysis_debug (source main.py 770-799).

HTTP adaptation only: decode bodies, call logical runs, encode results/errors. Locks,
session existence, journal format and replay rules live in backend_logic. Bodies are
strict (unknown keys -> 422) like the source StrictModel: a misspelled replay factor
must never silently run the unedited baseline.
"""

from typing import Literal, NoReturn

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import ConfigDict
from pydantic.dataclasses import dataclass

from backend_logic.runtime.application.capture.run import run as capture_model_binding
from backend_logic.runtime.application.contracts import RuntimeUnavailableError
from backend_logic.sessions.diagnostics.analysis_debug.contracts import (
    Input as AnalysisDebugInput,
)
from backend_logic.sessions.diagnostics.analysis_debug.run import run as run_analysis_debug
from backend_logic.sessions.diagnostics.analysis_state.contracts import (
    Input as AnalysisStateInput,
)
from backend_logic.sessions.diagnostics.analysis_state.run import run as run_analysis_state
from backend_logic.sessions.diagnostics.replay.contracts import ArchivedSource
from backend_logic.sessions.diagnostics.replay.contracts import Input as ReplayInput
from backend_logic.sessions.diagnostics.replay.run import run as run_replay
from backend_logic.sessions.errors import SessionNotFoundError
from backend_logic.sessions.state.contracts import SessionId

from .contracts import AppDependencies, JsonValue

_NO_STORE = {"Cache-Control": "no-store"}


@dataclass(config=ConfigDict(extra="forbid"))
class ArchivedSourceBody:
    session_id: str
    agent: str
    turn_number: int
    request: JsonValue
    payload_sha256: str


@dataclass(config=ConfigDict(extra="forbid"))
class ReplayBody:
    agent: str
    turn_number: int | None = None
    occurrence: int = -1
    append_to_system: str = ""
    replace_old: str = ""
    replace_new: str = ""
    runs: int = 1
    max_tokens: int = 0
    transport: Literal["http", "curl"] = "http"
    recorded_source: ArchivedSourceBody | None = None


@dataclass(config=ConfigDict(extra="forbid"))
class AnalysisDebugBody:
    offset: int = 0
    limit: int = 200


def _raise_http_error(error: Exception) -> NoReturn:
    # Source maps domain ValueError (incl. replay refusals, corrupt journal) to 422.
    if isinstance(error, SessionNotFoundError):
        raise HTTPException(status_code=404, detail=str(error)) from error
    if isinstance(error, RuntimeUnavailableError):
        raise HTTPException(status_code=503, detail=str(error)) from error
    if isinstance(error, ValueError):
        raise HTTPException(status_code=422, detail=str(error)) from error
    raise error


def register_diagnostics(app: FastAPI, deps: AppDependencies) -> None:
    @app.post("/session/{session_id}/replay")
    async def replay(session_id: str, body: ReplayBody) -> JSONResponse:
        try:
            # Capture at operation entry, BEFORE the logical run waits for the session lock.
            binding = capture_model_binding(deps.runtime)
            archived = body.recorded_source
            output = await run_replay(
                ReplayInput(
                    SessionId(session_id),
                    body.agent,
                    body.turn_number,
                    body.occurrence,
                    body.append_to_system,
                    body.replace_old,
                    body.replace_new,
                    body.runs,
                    body.max_tokens,
                    body.transport,
                    None
                    if archived is None
                    else ArchivedSource(
                        archived.session_id,
                        archived.agent,
                        archived.turn_number,
                        archived.request,
                        archived.payload_sha256,
                    ),
                ),
                binding=binding,
                store=deps.runtime.store,
                locks=deps.runtime.locks,
                new_operation_id=deps.new_operation_id,
            )
        except Exception as error:
            _raise_http_error(error)
        runs: list[JsonValue] = [
            {"chars": item.chars, "content": item.content} for item in output.runs
        ]
        payload: dict[str, JsonValue] = {
            "agent": output.agent,
            "turn_number": output.turn_number,
            "recorded_model": output.recorded_model,
            "active_model": output.active_model,
            "provider": output.provider,
            "api_base": output.api_base,
            "transport": output.transport,
            "source_payload_sha256": output.source_payload_sha256,
            "source_session_id": output.source_session_id,
            "source_kind": output.source_kind,
            "payload_sha256": output.payload_sha256,
            "runs": runs,
        }
        return JSONResponse(payload, headers=_NO_STORE)

    @app.post("/session/{session_id}/analysis_state")
    async def analysis_state(session_id: str) -> Response:
        try:
            output = await run_analysis_state(
                AnalysisStateInput(SessionId(session_id)),
                store=deps.runtime.store,
                locks=deps.runtime.locks,
            )
        except Exception as error:
            _raise_http_error(error)
        # Already canonical JSON bytes from the persistence codec; no re-encoding here.
        return Response(
            content=output.encoded.data, media_type="application/json", headers=_NO_STORE
        )

    @app.post("/session/{session_id}/analysis_debug")
    async def analysis_debug(session_id: str, body: AnalysisDebugBody) -> JSONResponse:
        try:
            page = await run_analysis_debug(
                AnalysisDebugInput(SessionId(session_id), body.offset, body.limit),
                store=deps.runtime.store,
                locks=deps.runtime.locks,
            )
        except Exception as error:
            _raise_http_error(error)
        entries: list[JsonValue] = list(page.entries)
        payload: dict[str, JsonValue] = {"entries": entries, "next_offset": page.next_offset}
        return JSONResponse(payload, headers=_NO_STORE)
