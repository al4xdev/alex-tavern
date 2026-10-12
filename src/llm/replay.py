"""Owner-runtime replay of recorded requests; no configuration or OAuth bootstrap."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from copy import deepcopy
from typing import Any, Literal, Protocol

import httpx
from pydantic import Field

from src.config import llm_request_options
from src.llm.adapters import get_provider_adapter
from src.llm.adapters.base import PreparedRequest
from src.llm.client import _CredentialBudget, chat_completion, resolve_llm_timeout
from src.llm.debug_log import read_entries_page, redact
from src.pydantic_compat import StrictModel
from src.store.locks import session_lock
from src.store.sessions import SessionNotFoundError, load_game

MAX_CAPTURE_BYTES = 4 * 1024 * 1024
MAX_REPLAY_TIMEOUT = 300.0
SCHEMA_TAIL_MARKER = "\n\nReturn only one JSON object"


class ArchivedReplaySource(StrictModel):
    """Trusted local exported evidence, not proof of origin or a new world turn."""

    session_id: str = Field(min_length=1, max_length=128)
    agent: str = Field(min_length=1, max_length=256)
    turn_number: int = Field(ge=0)
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    request: dict[str, Any]
    payload_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ReplayCallRequest(StrictModel):
    """Only declared replay factors may be supplied by a caller."""

    agent: str = Field(min_length=1, max_length=256)
    turn_number: int | None = Field(default=None, ge=0)
    occurrence: int = -1
    append_to_system: str = Field(default="", max_length=65536)
    replace_old: str = Field(default="", max_length=65536)
    replace_new: str = Field(default="", max_length=65536)
    runs: int = Field(default=1, ge=1, le=5)
    max_tokens: int = Field(default=0, ge=0, le=131072)
    transport: Literal["http", "curl"] = "http"
    recorded_source: ArchivedReplaySource | None = None


class ReplayRuntime(Protocol):
    server_config: dict[str, Any]
    llm_client: httpx.AsyncClient


def payload_hash(payload: object) -> str:
    """Stable semantic hash, not a claim about HTTP serialization bytes."""
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _edit_messages(messages: list[dict], request: ReplayCallRequest) -> list[dict]:
    edited = deepcopy(messages)
    if request.replace_new and not request.replace_old:
        raise ValueError("replace_new requires replace_old")
    if not (request.append_to_system or request.replace_old):
        return edited
    instructions = [m for m in edited if m.get("role") in ("system", "developer")]
    if len(instructions) != 1:
        raise ValueError("Recorded call has no unambiguous instruction message")
    system = instructions[0]
    if system is None or not isinstance(system.get("content"), str):
        raise ValueError("Recorded call has no textual system message")
    head, marker, tail = system["content"].partition(SCHEMA_TAIL_MARKER)
    if request.replace_old:
        if head.count(request.replace_old) != 1:
            raise ValueError("replace_old must occur exactly once in the instruction body")
        head = head.replace(request.replace_old, request.replace_new)
    if request.append_to_system:
        head = head.rstrip("\n") + "\n" + request.append_to_system.strip("\n") + "\n"
    system["content"] = head + marker + tail
    return edited


def _prepare_record(
    record: dict[str, Any], request: ReplayCallRequest
) -> tuple[PreparedRequest, dict | None]:
    source = record["request"]
    payload = deepcopy(source["payload"])
    messages = source["messages"]
    response_format = source["response_format"]
    if (
        not isinstance(payload, dict)
        or not isinstance(messages, list)
        or not all(isinstance(message, dict) for message in messages)
    ):
        raise ValueError("Recorded production request has invalid payload/messages")
    if response_format is not None and not isinstance(response_format, dict):
        raise ValueError("Recorded production request has invalid response format")
    schema = (response_format or {}).get("json_schema")
    # Responses retains its schema even if the recorded semantic format is absent.
    native_format = payload.get("text", {}).get("format", {})
    if schema is None and native_format.get("type") == "json_schema":
        schema = {"name": native_format["name"], "schema": native_format["schema"]}
    edited = _edit_messages(messages, request)
    if request.append_to_system or request.replace_old:
        # A variant modifies the already-adapted body in place. Re-running an
        # adapter here would duplicate schema/policies and contaminate the draw.
        keys = [key for key in ("messages", "input") if key in payload]
        if len(keys) != 1 or payload[keys[0]] != messages:
            raise ValueError("Recorded payload lacks an unambiguous editable message projection")
        payload[keys[0]] = edited
    tokens = source["max_tokens"]
    if isinstance(tokens, bool) or not isinstance(tokens, int) or not 0 < tokens <= 131072:
        raise ValueError("Recorded output budget must be an integer in 1..131072")
    if request.max_tokens:
        keys = [key for key in ("max_tokens", "max_output_tokens") if key in payload]
        if len(keys) != 1:
            raise ValueError("Recorded payload lacks an unambiguous output budget")
        tokens = request.max_tokens
        payload[keys[0]] = tokens
    return PreparedRequest(payload, edited, response_format, tokens), schema


def _config_quote(value: str) -> str:
    if any(ord(char) < 32 and char not in "\n\r\t" for char in value):
        raise ValueError("Invalid curl configuration value")
    return (
        '"'
        + value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        + '"'
    )


async def _bounded_read(stream: asyncio.StreamReader) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while chunk := await stream.read(65536):
        size += len(chunk)
        if size > MAX_CAPTURE_BYTES:
            raise ValueError("Curl response exceeds capture limit")
        chunks.append(chunk)
    return b"".join(chunks)


async def curl_transport(
    url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float
) -> httpx.Response:
    """Fixed flags, isolated environment and bounded in-memory captures.

    Only the owner calls this with its adapter URL and resolved credentials.
    stderr is deliberately not surfaced: even a malformed provider response or
    subprocess diagnostic must not export an access/refresh token.
    """
    timeout = min(timeout, MAX_REPLAY_TIMEOUT)
    lines = [
        "url = " + _config_quote(url),
        'request = "POST"',
        'header = "Content-Type: application/json"',
        "silent",
        "show-error",
        'noproxy = "*"',
        'proto = "=http,https"',
        "max-redirs = 0",
        f"max-time = {timeout}",
        f"max-filesize = {MAX_CAPTURE_BYTES}",
        'write-out = "\\n%{http_code}"',
        "data-binary = " + _config_quote(json.dumps(payload, ensure_ascii=False)),
    ]
    for key, value in headers.items():
        if any(char in key + value for char in "\r\n\x00") or ":" in key:
            raise ValueError("Invalid provider credential header")
        lines.append("header = " + _config_quote(key + ": " + value))
    config_bytes = ("\n".join(lines) + "\n").encode()
    if len(config_bytes) > MAX_CAPTURE_BYTES:
        raise ValueError("Curl request exceeds capture limit")
    process = None
    tasks: list[asyncio.Task] = []
    try:
        async with asyncio.timeout(timeout + 2):
            process = await asyncio.create_subprocess_exec(
                "curl",
                "--disable",
                "--config",
                "-",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={"PATH": "/usr/bin:/bin"},
            )
            assert (
                process.stdin is not None
                and process.stdout is not None
                and process.stderr is not None
            )
            # Drain output while writing: a large error response must not deadlock
            # the input pipe, and the same deadline bounds all three streams.
            tasks = [
                asyncio.create_task(_bounded_read(process.stdout)),
                asyncio.create_task(_bounded_read(process.stderr)),
            ]
            process.stdin.write(config_bytes)
            await process.stdin.drain()
            process.stdin.close()
            stdout, _stderr = await asyncio.gather(*tasks)
            code = await process.wait()
        if code != 0:
            raise ValueError("Curl provider transport failed")
        body, separator, status = stdout.rpartition(b"\n")
        if not separator or len(status) != 3 or not status.isdigit():
            raise ValueError("Curl returned no valid HTTP status")
        return httpx.Response(int(status), content=body, request=httpx.Request("POST", url))
    except BaseException:
        if process is not None and process.returncode is None:
            process.kill()
            await process.wait()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        raise


async def replay_recorded_call(
    runtime: ReplayRuntime, session_id: str, request: ReplayCallRequest
) -> dict[str, Any]:
    """Replay under the session transaction; the HTTP route must not acquire it."""
    async with session_lock(session_id):
        if load_game(session_id) is None:
            raise SessionNotFoundError(session_id)
        if request.recorded_source is not None:
            source = request.recorded_source
            if request.occurrence != -1 or source.agent != request.agent:
                raise ValueError("Archived replay source does not match the requested selector")
            if request.turn_number is not None and source.turn_number != request.turn_number:
                raise ValueError("Archived replay source turn does not match")
            if payload_hash(source.request.get("payload")) != source.payload_sha256:
                raise ValueError("Archived replay payload hash does not match")
            record = source.model_dump(exclude={"payload_sha256"})
        else:
            page = read_entries_page(session_id, 0, 1000)
            if page["next_offset"] is not None:
                raise ValueError(
                    "Replay source exceeds 1000 records; select a bounded experimental session"
                )
            matches = [
                r
                for r in page["entries"]
                if r.get("agent") == request.agent
                and (request.turn_number is None or r.get("turn_number") == request.turn_number)
                and isinstance(r.get("request"), dict)
            ]
            if not matches:
                raise ValueError("No matching recorded LLM call")
            try:
                record = matches[request.occurrence]
            except IndexError:
                raise ValueError("Recorded call occurrence out of range") from None
        config = deepcopy(runtime.server_config)
        options = llm_request_options(config)
        provider = options["provider"]
        model = config["model"]
        # Old adapted messages are not canonical cross-provider input. Refuse
        # rather than silently accumulate another provider's schema instructions.
        if record.get("provider") != provider or record.get("model") != model:
            raise ValueError("Replay requires the recorded provider and model to remain active")
        adapter = get_provider_adapter(provider)  # Fail before network for an absent plugin.
        try:
            source_base = record["request"]["provider_options"]["api_base"]
            if source_base != options["api_base"]:
                raise ValueError("Replay requires the recorded endpoint to remain active")
            adapter.validate_api_base(source_base)
            prepared, schema = _prepare_record(record, request)
        except (KeyError, TypeError, AttributeError):
            raise ValueError("Recorded production payload is incomplete") from None
        if prepared.payload.get("model") != model:
            raise ValueError("Recorded payload model does not match source metadata")
        source_hash = payload_hash(record["request"]["payload"])
        operation = f"replay:{uuid.uuid4().hex}"

        async def run_draw(draw: int) -> dict[str, Any]:
            budget = _CredentialBudget()
            try:
                content = await chat_completion(
                    runtime.llm_client,
                    prepared.messages,
                    model=model,
                    response_format=prepared.response_format,
                    json_schema=schema,
                    validation_schema=schema["schema"] if schema is not None else None,
                    max_tokens=prepared.max_tokens,
                    timeout=min(resolve_llm_timeout(config), MAX_REPLAY_TIMEOUT),
                    session_id=session_id,
                    turn_number=record["turn_number"],
                    agent=f"{request.transport}-replay:{request.agent}",
                    operation_id=f"{operation}:{draw + 1}",
                    _prepared_request=prepared,
                    _credential_budget=budget,
                    _transport=curl_transport if request.transport == "curl" else None,
                    **options,
                )
            except Exception as error:
                # Preserve the attempt evidence in the shared log; never expose
                # exception chains or raw provider/subprocess diagnostics.
                safe = redact(str(error), tuple(budget.sensitive_values))
                raise ValueError(f"Replay provider call failed: {safe}") from None
            safe_content = redact(content, tuple(budget.sensitive_values))
            return {"chars": len(safe_content), "content": safe_content}

        # All physical attempts finish/log before reporting a failed experiment.
        # gather preserves planned draw order, independent of completion order.
        results = await asyncio.gather(
            *(run_draw(draw) for draw in range(request.runs)),
            return_exceptions=True,
        )
        outputs = []
        for result in results:
            if isinstance(result, BaseException):
                raise result
            outputs.append(result)
        return {
            "agent": record["agent"],
            "turn_number": record["turn_number"],
            "recorded_model": record["model"],
            "active_model": model,
            "provider": provider,
            "api_base": source_base,
            "transport": request.transport,
            "source_payload_sha256": source_hash,
            "source_session_id": (
                request.recorded_source.session_id
                if request.recorded_source is not None
                else session_id
            ),
            "source_kind": "archive" if request.recorded_source is not None else "log",
            "payload_sha256": payload_hash(prepared.payload),
            "runs": outputs,
        }
