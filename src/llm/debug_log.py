"""Concurrency-safe append-only session debug log.

Every entry shares one envelope — ``ts``, ``session_id``, ``turn_number``,
``agent`` — and adds its own fields. The envelope is written in exactly one
place (``_emit``) so a new event cannot forget a field and the whole log stays
queryable by turn: this file is the raw material for ``tools/replay_session.py``,
``tools/analyze_memory_run.py`` and the frontend's debug drawer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, quote_plus

from src.llm.tokens import estimate_prompt_tokens
from src.store.locks import append_lock
from src.store.sessions import session_debug_path


def _append(session_id: str, entry: dict[str, Any]) -> None:
    if not session_id:
        return
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with append_lock(session_id):
        path = session_debug_path(session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()


def _emit(session_id: str, agent: str, turn_number: int = 0, **fields: Any) -> None:
    """Append one entry under the canonical envelope."""
    _append(
        session_id,
        {
            "ts": datetime.now(UTC).isoformat(),
            "session_id": session_id,
            "turn_number": turn_number,
            "agent": agent,
            **fields,
        },
    )


def read_entries(session_id: str, limit: int) -> list[dict[str, Any]]:
    """Read a bounded, complete snapshot while excluding any in-progress append."""
    if limit <= 0:
        return []
    with append_lock(session_id):
        path = session_debug_path(session_id)
        if not path.exists():
            return []
        entries: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                entries.append(value)
        return entries


def read_entries_page(session_id: str, offset: int, limit: int) -> dict[str, Any]:
    """Read an append-only prefix page without silently dropping analysis evidence."""
    if offset < 0 or not 1 <= limit <= 1000:
        raise ValueError("Debug pagination requires offset >= 0 and limit in 1..1000")
    with append_lock(session_id):
        path = session_debug_path(session_id)
        entries: list[dict[str, Any]] = []
        if not path.exists():
            return {"entries": entries, "next_offset": None}
        index = 0
        with path.open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError:
                    raise ValueError(f"Invalid debug record at line {line_number}") from None
                if not isinstance(value, dict):
                    raise ValueError(f"Invalid debug record at line {line_number}")
                if index >= offset:
                    if len(entries) == limit:
                        return {"entries": entries, "next_offset": offset + limit}
                    entries.append(value)
                index += 1
        return {"entries": entries, "next_offset": None}


def log_turn_input(
    session_id: str,
    turn_number: int,
    speech: str,
    thought: str,
    action: str,
    requested_force_speaker: str | None,
    event: str = "",
    skip: bool = False,
) -> None:
    """Append the exact API turn payload before any LLM call for that turn."""
    _emit(
        session_id,
        "turn_input",
        turn_number,
        input={
            "speech": speech,
            "thought": thought,
            "action": action,
            "force_speaker": requested_force_speaker,
            "event": event,
            "skip": skip,
        },
    )


def log_effective_turn_input(
    session_id: str,
    turn_number: int,
    value: dict[str, Any],
    effective_force_speaker: str | None,
    transformed_fields: list[str],
) -> None:
    """Append the post-plugin input that becomes authoritative history."""
    _emit(
        session_id,
        "turn_input_effective",
        turn_number,
        input=value,
        effective_force_speaker=effective_force_speaker,
        transformed_fields=transformed_fields,
    )


def log_command_input(
    session_id: str,
    turn_number: int,
    *,
    operation_id: str,
    command: str,
    plugin_id: str,
    plugin_version: str,
    input_metadata: dict[str, Any],
) -> None:
    """Record a utility command without ever persisting uploaded Base64 data."""
    _emit(
        session_id,
        "command_input",
        turn_number,
        operation_id=operation_id,
        command=command,
        plugin_id=plugin_id,
        plugin_version=plugin_version,
        input=input_metadata,
    )


def log_command_result(
    session_id: str,
    turn_number: int,
    *,
    operation_id: str,
    command: str,
    plugin_id: str,
    plugin_version: str,
    status: str,
    result_kind: str,
    error_type: str | None = None,
    error: str | None = None,
) -> None:
    """Record the command outcome while keeping the potentially large draft out of the log."""
    _emit(
        session_id,
        "command_result",
        turn_number,
        operation_id=operation_id,
        command=command,
        plugin_id=plugin_id,
        plugin_version=plugin_version,
        status=status,
        result_kind=result_kind,
        error_type=error_type,
        error=error,
    )


@dataclass(frozen=True, slots=True)
class LlmCallRequest:
    """What was sent to the provider for one attempt (no credentials)."""

    agent: str
    model: str
    messages: list[dict]
    max_tokens: int
    response_format: dict | None
    provider: str
    api_base: str
    thinking_enabled: bool
    # A guard retry is a SECOND structured call the agent chose to make after
    # reading the first answer (repetition, whisper leak, malformed action) -
    # not a transport retry. Both carry attempt_number 1, so a tool counting
    # only that field reports "zero retries" for a turn that called the model
    # twice (task 54, finding 7).
    guard_retry: str = ""
    operation_id: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    sensitive_values: tuple[str, ...] = field(default=(), repr=False)


def redact(value: Any, known_values: tuple[str, ...] = ()) -> Any:
    """Redact nested secret fields and credentials echoed in arbitrary text."""
    if isinstance(value, dict):
        return {
            redact(key, known_values): "[REDACTED]"
            if str(key).lower().replace("-", "").replace("_", "")
            in {
                "apikey",
                "accesstoken",
                "refreshtoken",
                "idtoken",
                "authorization",
                "clientsecret",
                "devicecode",
                "password",
                "token",
                "secret",
                "cookie",
                "setcookie",
            }
            else redact(item, known_values)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item, known_values) for item in value]
    if isinstance(value, str):
        variants = {
            variant
            for secret in known_values
            if secret
            for variant in (secret, quote(secret, safe=""), quote_plus(secret, safe=""))
        }
        for secret in sorted(variants, key=len, reverse=True):
            value = value.replace(secret, "[REDACTED]")
        # Structured content is often a JSON string rather than an object.
        try:
            structured = json.loads(value)
        except (ValueError, TypeError):
            return value
        if isinstance(structured, (dict, list)):
            safe = redact(structured, known_values)
            if safe != structured:
                return json.dumps(safe, ensure_ascii=False)
    return value


@dataclass(frozen=True, slots=True)
class LlmCallOutcome:
    """What came back from that attempt, successful or not."""

    content: str | None
    error: BaseException | None
    duration_ms: float
    attempt_number: int
    usage: dict[str, Any] | None = None
    cache_hit_tokens: int | None = None
    cache_miss_tokens: int | None = None
    response_envelope: object | None = None


def _redact_fragments(value: Any, secrets: tuple[str, ...]) -> None:
    """A token split across streamed deltas must not be reconstructible in logs."""
    deltas: list[tuple[dict, str]] = []

    def contains_secret(text: str) -> bool:
        return any(secret and secret in text for secret in secrets)

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                if key == "delta" and isinstance(child, str):
                    deltas.append((node, key))
                else:
                    visit(child)
        elif isinstance(node, list):
            parts = [
                part
                for part in node
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ]
            if contains_secret("".join(part["text"] for part in parts)):
                for part in parts:
                    part["text"] = "[REDACTED]"
            for child in node:
                visit(child)

    visit(value)
    if contains_secret("".join(node[key] for node, key in deltas)):
        for node, key in deltas:
            node[key] = "[REDACTED]"


def _response_evidence(value: object | None, secrets: tuple[str, ...]) -> dict | None:
    """Keep bounded, redacted provider envelopes even when extraction fails."""
    if value is None:
        return None
    safe = redact(value, secrets)
    _redact_fragments(safe, secrets)
    size = len(json.dumps(safe, ensure_ascii=False).encode("utf-8"))
    if size > 4 * 1024 * 1024:
        return {"capture": "omitted", "reason": "size_limit", "size_bytes": size}
    return {"capture": "complete", "body": safe, "size_bytes": size}


def log_llm_call(
    session_id: str,
    turn_number: int,
    request: LlmCallRequest,
    outcome: LlmCallOutcome,
) -> None:
    """Append one raw request/result attempt without secrets.

    Request and outcome are objects rather than seventeen positional parameters:
    the two call sites in ``llm/client.py`` differ only in the outcome, and a
    swapped pair of positions was a bug no test could have caught.
    """
    if not session_id:
        return
    error = outcome.error

    def emit(**fields: Any) -> None:
        _emit(session_id, request.agent, turn_number, **redact(fields, request.sensitive_values))

    emit(
        operation_id=request.operation_id,
        provider=request.provider,
        model=request.model,
        request={
            "payload": request.payload,
            "messages": request.messages,
            "max_tokens": request.max_tokens,
            "response_format": request.response_format,
            "provider_options": {
                "api_base": request.api_base,
                "thinking_enabled": request.thinking_enabled,
                "output_budget_supported": any(
                    key in request.payload for key in ("max_tokens", "max_output_tokens")
                ),
            },
        },
        response=outcome.content,
        response_envelope=_response_evidence(outcome.response_envelope, request.sensitive_values),
        guard_retry=request.guard_retry,
        usage=outcome.usage,
        prompt_cache=(
            {"hit_tokens": outcome.cache_hit_tokens, "miss_tokens": outcome.cache_miss_tokens}
            if outcome.cache_hit_tokens is not None or outcome.cache_miss_tokens is not None
            else None
        ),
        error=(str(error) or repr(error)) if error is not None else None,
        error_type=type(error).__name__ if error is not None else None,
        error_repr=repr(error) if error is not None else None,
        duration_ms=outcome.duration_ms,
        attempt_number=outcome.attempt_number,
        prompt_chars=sum(len(str(message.get("content", ""))) for message in request.messages),
        prompt_estimated_tokens=estimate_prompt_tokens(request.messages),
    )


def log_whisper_output_guard(
    session_id: str,
    turn_number: int,
    character_id: str,
    outcome: str,
    leaked_tokens: list[str],
    attempt_number: int,
) -> None:
    """Record the Character output guard acting on a whispered-secret leak.

    ``outcome`` is "retried" (a correction was sent and the model got another
    attempt) or "redacted" (last resort: secret tokens replaced in the recorded
    speech).
    """
    _emit(
        session_id,
        "whisper_output_guard",
        turn_number,
        character_id=character_id,
        outcome=outcome,
        leaked_tokens=leaked_tokens,
        attempt_number=attempt_number,
    )


def log_audible_speech_drop(
    session_id: str,
    turn_number: int,
    subject_id: str,
    reason: str,
    detail: str = "",
) -> None:
    """Record a Director ``audible_speech`` event that did NOT become a record.

    Every refusal on this channel is a line the reader will never see, so none of
    them may be silent (task 65). ``reason`` is one of ``echo``,
    ``whisper_leak``, ``internal_id`` or ``foreign_language``; ``detail`` carries
    the evidence that decided it.
    """
    _emit(
        session_id,
        "audible_speech_drop",
        turn_number,
        subject_id=subject_id,
        reason=reason,
        detail=detail,
    )


def log_zone_link_dropped(
    session_id: str,
    turn_number: int,
    zone: str,
    dropped: list[str],
) -> None:
    """Record an audibility link naming a zone the scene does not have (task 67).

    The old code filtered these out inside a list comprehension, so a link to a
    zone that was never created went nowhere and left no trace. A missing edge is
    invisible until somebody shouts across it several turns later.
    """
    _emit(
        session_id,
        "zone_link_dropped",
        turn_number,
        zone=zone,
        dropped=list(dropped),
    )


def log_sibling_zones_linked(
    session_id: str,
    zone: str,
    other: str,
    prefix: str,
) -> None:
    """Record two positions inside one place being made mutually audible (task 76).

    Logged because it is a graph edge nobody asked for. The rule is right on 11
    of the 13 pairs it fires on across the archive, and the 2 it gets wrong are
    shipped deliberately — so when an audience later looks too wide, this is the
    line that says which invented edge did it.
    """
    _emit(
        session_id,
        "sibling_zones_linked",
        0,
        zone=zone,
        other=other,
        prefix=prefix,
    )


def log_witness_clamp(
    session_id: str,
    turn_number: int,
    subject_id: str,
    proposed: int,
    kept: int,
) -> None:
    """Record the deterministic clamp deleting most of a proposed witness list.

    Task 67: a clamp that empties a witness list is a graph bug every time, and
    it should never be silent - this is what would have surfaced the defect two
    batteries ago. Logged for severe partial losses too, because a shout heard by
    ONE person in a hall of twenty-one is the same bug one witness short of
    emptiness, and the metric that only counted emptiness missed 17 of 19 such
    records on a live cell.
    """
    _emit(
        session_id,
        "witness_clamp",
        turn_number,
        subject_id=subject_id,
        proposed=proposed,
        kept=kept,
        lost_share=round((proposed - kept) / proposed, 3) if proposed else 0.0,
    )


def log_undo(session_id: str, turn_number: int, removed_records: int) -> None:
    _emit(session_id, "undo", turn_number, removed_records=removed_records)


def log_compact(
    session_id: str,
    cutoff_turn_number: int,
    evicted_records: int,
    kept_records: int,
    *,
    checkpoint_id: str,
    trigger: str,
    turn_number: int = 0,
    estimated_context_tokens: int | None = None,
    threshold_tokens: int | None = None,
) -> None:
    _emit(
        session_id,
        "compact",
        turn_number,
        status="compacted",
        trigger=trigger,
        checkpoint_id=checkpoint_id,
        cutoff_turn_number=cutoff_turn_number,
        evicted_records=evicted_records,
        kept_records=kept_records,
        estimated_context_tokens=estimated_context_tokens,
        threshold_tokens=threshold_tokens,
    )


def log_drive_decision(
    session_id: str,
    turn_number: int,
    *,
    fired: bool,
    probability: float,
    quiet_turns: int,
    roll: float,
    event_seed: str = "",
) -> None:
    """One autonomous-event scheduler decision (Task 33), fired or not."""
    _emit(
        session_id,
        "drive_scheduler",
        turn_number,
        fired=fired,
        probability=probability,
        quiet_turns=quiet_turns,
        roll=roll,
        event_seed=event_seed,
    )


def log_scenario_contract_warning(session_id: str, *, phrases: list[str]) -> None:
    """A scenario's own directives named the operator (AGENTS.md section 3).

    Written, never acted on: the directives belong to whoever wrote the
    scenario, and silently rewriting narrative text is a worse failure than the
    leak it would hide. See src/prompt_contract.py for the rule.
    """
    _emit(session_id, "scenario_contract", 0, status="operator_ontology", phrases=phrases)


def log_time_skip(
    session_id: str,
    turn_number: int,
    *,
    ticks: int,
    summary: str,
    narrative_tick_after: int,
) -> None:
    """One applied time compression (Task 40 v2): Director request, code clamp."""
    _emit(
        session_id,
        "time_skip",
        turn_number,
        ticks=ticks,
        summary=summary,
        narrative_tick_after=narrative_tick_after,
    )


def log_burst(
    session_id: str,
    turn_number: int,
    *,
    beat_count: int,
    stop_reason: str,
    first_turn: int,
) -> None:
    """One autonomous burst outcome (Task 37): how many beats and why it stopped."""
    _emit(
        session_id,
        "autonomous_burst",
        turn_number,
        beat_count=beat_count,
        first_turn=first_turn,
        stop_reason=stop_reason,
    )


def log_unanswered_player(session_id: str, turn_number: int, *, present_characters: int) -> None:
    """The player spoke or acted and the Director routed nobody to answer.

    Measured, not assumed: 2026-07-21 review found turns where a message to a
    full room produced ``next_speakers: []`` and read as the world ignoring the
    player. This line makes the rate countable in any future session.
    """
    _emit(session_id, "unanswered_player", turn_number, present_characters=present_characters)


def log_roteiro_decision(
    session_id: str,
    turn_number: int,
    *,
    action: str,
    reason: str,
    beat_id: str,
    anchors_missing: list[str],
    actors_missing: list[str],
) -> None:
    """One deterministic roteiro replan decision (Task 38) and its evidence."""
    _emit(
        session_id,
        "roteiro_replan",
        turn_number,
        action=action,
        reason=reason,
        beat_id=beat_id,
        anchors_missing=anchors_missing,
        actors_missing=actors_missing,
    )


def log_compaction_status(
    session_id: str,
    turn_number: int,
    *,
    status: str,
    trigger: str,
    estimated_context_tokens: int | None,
    threshold_tokens: int | None,
    reason: str = "",
    error: BaseException | None = None,
) -> None:
    """Record why an automatic compaction did or did not happen.

    The error MESSAGE is deliberately never written here, unlike ``log_llm_call``:
    a summarizer failure carries the private world summary it was building, and
    this entry is read back by tools and by the frontend debug drawer. Only the
    exception's type and a sanitized qualified name are safe to keep, which is
    enough to tell provider flake from a bug (locked by
    ``tests/test_compaction.py``).
    """
    _emit(
        session_id,
        "compaction_status",
        turn_number,
        status=status,
        trigger=trigger,
        estimated_context_tokens=estimated_context_tokens,
        threshold_tokens=threshold_tokens,
        reason=reason,
        error=None,
        error_type=type(error).__name__ if error is not None else None,
        error_repr=(
            f"<{type(error).__module__}.{type(error).__qualname__}>" if error is not None else None
        ),
    )


def log_restore_compaction(
    session_id: str, restored: bool, reason: str, turn_number: int = 0
) -> None:
    _emit(session_id, "restore_compaction", turn_number, restored=restored, reason=reason)


def log_presence_change(
    session_id: str,
    *,
    origin: str,
    changed_ids: list[str],
    revision: int,
    edit_id: str,
    turn_number: int = 0,
) -> None:
    _emit(
        session_id,
        "presence_change",
        turn_number,
        origin=origin,
        changed_ids=changed_ids,
        revision=revision,
        edit_id=edit_id,
    )


def log_presence_undo(session_id: str, restored: bool, reason: str, turn_number: int = 0) -> None:
    _emit(session_id, "presence_undo", turn_number, restored=restored, reason=reason)


def log_session_setup_change(
    session_id: str, *, revision: int, fields: list[str], turn_number: int = 0
) -> None:
    """Record an explicit out-of-band edit to the materialized session snapshot."""
    _emit(
        session_id,
        "session_setup_change",
        turn_number,
        revision=revision,
        fields=fields,
    )
