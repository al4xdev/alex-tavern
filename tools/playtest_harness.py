"""Run repeatable queued playtest suites through the application's HTTP boundary.

Two compositions share scheduling, narrative execution and analysis:

- `--app-url`: an existing app (the sole owner of plugins, provider binding and
  credentials) runs new experimental sessions, exported to the output directory.
- standalone (default): this process opens its own isolated application over
  `<output>/runtime` with no plugins booted and the built-in `llama_cpp` provider
  pointed at `--llm-host`. It never reads or copies a credentials file.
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
import json
import re
import statistics
import tempfile
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx
from playtest_http import (
    AppConfig,
    HTTPRunner,
    PlaytestConfigurationError,
    assert_safe_output_dir,
    write_text,
)
from tool_evidence import (
    agent_of,
    attempt_failed,
    field_int,
    field_number,
    field_object,
    field_string,
    is_dispatched,
    is_event,
    is_terminal_attempt,
    prompt_text,
    read_journal,
    read_json_file,
    session_files,
    successful_content,
)

from backend_logic.conversation.confidentiality.contracts import ExposedSecrets, Redact
from backend_logic.conversation.confidentiality.run import run as confidentiality
from backend_logic.conversation.ontology.contracts import Input as OntologyInput
from backend_logic.conversation.ontology.run import run as scan_ontology
from backend_logic.llm.evidence.journal.contracts import JournalLine
from backend_logic.plugins.environment.contracts import EnvironmentBuildError
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import InputHistory, InputRecord
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Character

DEFAULT_SCENARIO_DIR = Path(__file__).resolve().parent / "playtests"
# The standalone app is in-process; this origin only names it for the HTTP client.
STANDALONE_APP_URL = "http://standalone-playtest.invalid"
RECALL_PATTERN_FIELDS = (
    "prompt_patterns",
    "prompt_forbidden_patterns",
    "reply_patterns",
    "reply_forbidden_patterns",
)
SECOND_PERSON_RE = re.compile(r"\b(?:you|your|yours|yourself|voc[êe]s?)\b", re.IGNORECASE)
CHARACTER_ACTION_RE = re.compile(
    r"\b(?:(?:I |eu )?(?:blink|stumble|lean|peer|stare|glance|grip|pull|raise|"
    r"hold|step|turn|arrumo|inclino|ergo|abaixo|toco|seguro|agarro|puxo|empurro|"
    r"levanto|ando|caminho|olho|encaro|viro|sorrio|pisco|tamborilo)|"
    r"(?:my |meus? |minhas? )(?:eyes|hands?|fingers?|grip|heart|body|feet|"
    r"olhos?|mãos?|dedos?|corpo|pés?))\b",
    re.IGNORECASE,
)

type OperationKind = Literal["suggest", "compact", "restore_compaction", "undo"]


@dataclass(frozen=True, slots=True)
class TurnEvent:
    speech: str
    thought: str
    action: str
    force_speaker: str | None
    skip: bool
    audience: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class RecallCheck:
    speech: str
    force_speaker: str
    required: bool
    audience: tuple[str, ...] | None
    prompt_patterns: tuple[str, ...]
    prompt_forbidden_patterns: tuple[str, ...]
    reply_patterns: tuple[str, ...]
    reply_forbidden_patterns: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RoutingCheck:
    speech: str
    thought: str
    action: str
    required: bool
    expected_speakers: tuple[str, ...]
    audience: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class Operation:
    kind: OperationKind


type Event = TurnEvent | RecallCheck | RoutingCheck | Operation


def event_kind(event: Event) -> str:
    match event:
        case TurnEvent():
            return "turn"
        case RecallCheck():
            return "recall_check"
        case RoutingCheck():
            return "routing_check"
        case Operation(kind):
            return kind


def _audience_document(audience: tuple[str, ...] | None) -> JsonValue:
    return None if audience is None else list(audience)


def event_document(event: Event) -> dict[str, JsonValue]:
    """The normalized event as recorded in the manifest's `input`."""
    match event:
        case TurnEvent():
            return {
                "type": "turn",
                "speech": event.speech,
                "thought": event.thought,
                "action": event.action,
                "force_speaker": event.force_speaker,
                "skip": event.skip,
                "audience": _audience_document(event.audience),
            }
        case RecallCheck():
            return {
                "type": "recall_check",
                "speech": event.speech,
                "thought": "",
                "action": "",
                "force_speaker": event.force_speaker,
                "required": event.required,
                "audience": _audience_document(event.audience),
                "prompt_patterns": list(event.prompt_patterns),
                "prompt_forbidden_patterns": list(event.prompt_forbidden_patterns),
                "reply_patterns": list(event.reply_patterns),
                "reply_forbidden_patterns": list(event.reply_forbidden_patterns),
            }
        case RoutingCheck():
            return {
                "type": "routing_check",
                "speech": event.speech,
                "thought": event.thought,
                "action": event.action,
                "force_speaker": None,
                "skip": False,
                "required": event.required,
                "expected_speakers": list(event.expected_speakers),
                "audience": _audience_document(event.audience),
            }
        case Operation(kind):
            return {"type": kind}


@dataclass(frozen=True, slots=True)
class Scenario:
    """One ordered conversation/operation sequence."""

    name: str
    description: str
    narrator_directives: str
    events: tuple[Event, ...]
    source_path: str
    session_config: dict[str, JsonValue] | None = None


@dataclass(frozen=True, slots=True)
class QueueTiming:
    """Timing for one job waiting for and holding a global harness slot."""

    queued_at: str
    wait_ms: float
    duration_ms: float


class ScenarioQueue:
    """Bound concurrent scenarios so HTTP timeouts do not become the implicit queue."""

    def __init__(self, max_in_flight: int) -> None:
        if max_in_flight < 1:
            raise PlaytestConfigurationError("max_in_flight must be at least 1")
        self._semaphore = asyncio.Semaphore(max_in_flight)

    async def run(
        self, operation: Callable[[], Awaitable[dict[str, JsonValue]]]
    ) -> dict[str, JsonValue]:
        queued_at = datetime.now(UTC).isoformat()
        queued = time.perf_counter()
        async with self._semaphore:
            started = time.perf_counter()
            result = await operation()
            finished = time.perf_counter()
        timing = QueueTiming(
            queued_at=queued_at,
            wait_ms=round((started - queued) * 1000, 3),
            duration_ms=round((finished - started) * 1000, 3),
        )
        result["queue"] = {
            "queued_at": timing.queued_at,
            "wait_ms": timing.wait_ms,
            "duration_ms": timing.duration_ms,
        }
        return result


def _require_string(value: JsonValue, label: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise PlaytestConfigurationError(f"{label} must be a string")
    return value


def _optional_text(raw: dict[str, JsonValue], key: str, label: str) -> str:
    value = raw.get(key, "")
    if not isinstance(value, str):
        raise PlaytestConfigurationError(f"{label} speech/thought/action must be strings")
    return value


def _required_flag(raw: dict[str, JsonValue], label: str) -> bool:
    required = raw.get("required", True)
    if not isinstance(required, bool):
        raise PlaytestConfigurationError(f"{label} required must be a boolean")
    return required


def _validated_audience(raw: dict[str, JsonValue], label: str) -> tuple[str, ...] | None:
    audience = raw.get("audience")
    if audience is None:
        return None
    if not isinstance(audience, list) or not audience:
        raise PlaytestConfigurationError(
            f"{label} audience must be a non-empty array of character IDs"
        )
    members: list[str] = []
    for member in audience:
        if not isinstance(member, str) or not member:
            raise PlaytestConfigurationError(
                f"{label} audience must be a non-empty array of character IDs"
            )
        members.append(member)
    return tuple(members)


def _patterns(raw: dict[str, JsonValue], field_name: str, label: str) -> tuple[str, ...]:
    raw_patterns = raw.get(field_name, [])
    message = f"{label} {field_name} must be an array of non-empty strings"
    if not isinstance(raw_patterns, list):
        raise PlaytestConfigurationError(message)
    patterns: list[str] = []
    for pattern in raw_patterns:
        if not isinstance(pattern, str) or not pattern:
            raise PlaytestConfigurationError(message)
        try:
            re.compile(pattern)
        except re.error as exc:
            raise PlaytestConfigurationError(
                f"{label} has invalid regex {pattern!r}: {exc}"
            ) from exc
        patterns.append(pattern)
    return tuple(patterns)


def _load_event(raw: JsonValue, index: int, path: Path) -> Event:
    if not isinstance(raw, dict):
        raise PlaytestConfigurationError(f"{path}: event {index} must be an object")
    event_type = raw.get("type")
    if event_type == "turn":
        label = f"{path}: turn event {index}"
        speech = _optional_text(raw, "speech", label)
        thought = _optional_text(raw, "thought", label)
        action = _optional_text(raw, "action", label)
        force_speaker = raw.get("force_speaker")
        skip = raw.get("skip", False)
        if not isinstance(skip, bool):
            raise PlaytestConfigurationError(f"{label} skip must be a boolean")
        if skip and (speech or thought or action):
            raise PlaytestConfigurationError(f"{label} skip cannot carry speech/thought/action")
        if not skip and not speech and not thought and not action:
            raise PlaytestConfigurationError(f"{label} needs speech, thought, action, or skip")
        if force_speaker is not None and not isinstance(force_speaker, str):
            raise PlaytestConfigurationError(f"{label} force_speaker must be a string or null")
        return TurnEvent(
            speech, thought, action, force_speaker, skip, _validated_audience(raw, label)
        )
    if event_type == "recall_check":
        label = f"{path}: recall_check {index}"
        patterns = {name: _patterns(raw, name, label) for name in RECALL_PATTERN_FIELDS}
        if not any(patterns.values()):
            raise PlaytestConfigurationError(f"{label} needs at least one pattern")
        return RecallCheck(
            speech=_require_string(raw.get("speech"), f"{label} speech"),
            force_speaker=_require_string(raw.get("force_speaker"), f"{label} force_speaker"),
            required=_required_flag(raw, label),
            audience=_validated_audience(raw, label),
            prompt_patterns=patterns["prompt_patterns"],
            prompt_forbidden_patterns=patterns["prompt_forbidden_patterns"],
            reply_patterns=patterns["reply_patterns"],
            reply_forbidden_patterns=patterns["reply_forbidden_patterns"],
        )
    if event_type == "routing_check":
        label = f"{path}: routing_check {index}"
        speech = _optional_text(raw, "speech", label)
        thought = _optional_text(raw, "thought", label)
        action = _optional_text(raw, "action", label)
        if not speech and not thought and not action:
            raise PlaytestConfigurationError(f"{label} needs speech, thought, or action")
        if raw.get("force_speaker") is not None:
            raise PlaytestConfigurationError(
                f"{label} must not force a speaker: it measures natural routing"
            )
        expected = raw.get("expected_speakers")
        message = f"{label} expected_speakers must be a non-empty array of character IDs"
        if not isinstance(expected, list) or not expected:
            raise PlaytestConfigurationError(message)
        speakers: list[str] = []
        for speaker in expected:
            if not isinstance(speaker, str) or not speaker:
                raise PlaytestConfigurationError(message)
            speakers.append(speaker)
        return RoutingCheck(
            speech,
            thought,
            action,
            _required_flag(raw, label),
            tuple(speakers),
            _validated_audience(raw, label),
        )
    if event_type in ("suggest", "compact", "restore_compaction", "undo"):
        match event_type:
            case "suggest":
                return Operation("suggest")
            case "compact":
                return Operation("compact")
            case "restore_compaction":
                return Operation("restore_compaction")
            case _:
                return Operation("undo")
    raise PlaytestConfigurationError(f"{path}: event {index} has unsupported type {event_type!r}")


def load_scenario(path: Path) -> Scenario:
    """Load and validate one scenario JSON file."""
    try:
        value = read_json_file(path)
    except (OSError, ValueError) as exc:
        raise PlaytestConfigurationError(f"Cannot load scenario {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise PlaytestConfigurationError(f"Scenario {path} must contain one JSON object")
    raw_session_config = value.get("session_config")
    if raw_session_config is not None and not isinstance(raw_session_config, dict):
        raise PlaytestConfigurationError(f"{path}: session_config must be an object")
    raw_events = value.get("events")
    if not isinstance(raw_events, list) or not raw_events:
        raise PlaytestConfigurationError(f"{path}: events must be a non-empty array")
    return Scenario(
        name=_require_string(value.get("name"), f"{path}: name"),
        description=_require_string(value.get("description", ""), f"{path}: description"),
        narrator_directives=_require_string(
            value.get("narrator_directives", ""),
            f"{path}: narrator_directives",
            allow_empty=True,
        ),
        events=tuple(
            _load_event(raw_event, index, path)
            for index, raw_event in enumerate(raw_events, start=1)
        ),
        source_path=str(path),
        session_config=raw_session_config,
    )


def prepare_output_dir(output_dir: Path | None) -> Path:
    """Create a fresh isolated output directory."""
    if output_dir is None:
        run_dir = Path(tempfile.mkdtemp(prefix="roleplay-playtest-suite-"))
    else:
        run_dir = output_dir.expanduser().resolve()
        assert_safe_output_dir(run_dir)
        try:
            run_dir.mkdir(parents=True, exist_ok=False)
        except FileExistsError as exc:
            raise PlaytestConfigurationError(f"Output directory already exists: {run_dir}") from exc
    assert_safe_output_dir(run_dir)
    return run_dir


def build_session_config(scenario: Scenario) -> dict[str, JsonValue] | None:
    """The scenario's start request body; the app's start case validates it."""
    body: dict[str, JsonValue] = {}
    if scenario.narrator_directives:
        body["narrator_directives"] = scenario.narrator_directives
    raw = scenario.session_config or {}
    if "characters" in raw:
        characters = raw["characters"]
        if not isinstance(characters, dict) or not characters:
            raise PlaytestConfigurationError(
                f"{scenario.source_path}: session_config.characters must be a non-empty object"
            )
        body["characters"] = characters
    if "scene" in raw:
        scene = raw["scene"]
        if not isinstance(scene, dict):
            raise PlaytestConfigurationError(
                f"{scenario.source_path}: session_config.scene must be an object"
            )
        body["scene"] = scene
    if "controlled_character_id" in raw:
        body["controlled_character_id"] = raw["controlled_character_id"]
    return body or None


def _character_lines(records: list[JournalLine], turn_number: int) -> list[JournalLine]:
    return [
        line
        for line in records
        if line.get("turn_number") == turn_number
        and agent_of(line).startswith("character:")
        and is_dispatched(line)
    ]


def _reply_texts(lines: list[JournalLine]) -> list[str]:
    parts: list[str] = []
    for line in lines:
        content = successful_content(line)
        if content is None:
            continue
        try:
            parsed: object = json.loads(content)
        except json.JSONDecodeError:
            parts.append(content)
            continue
        if isinstance(parsed, dict):
            for key in ("speech", "thought"):
                value = parsed.get(key)
                if isinstance(value, str):
                    parts.append(value)
        else:
            parts.append(content)
    return parts


def evaluate_recall_check(
    event: RecallCheck, turn_number: int, debug_records: list[JournalLine]
) -> dict[str, JsonValue]:
    """Match the recall patterns against what the character actually saw and answered.

    Prompt-level matches localize a loss before the provider (state/selection/prompt);
    reply-level matches localize it at the provider/model. A turn without any character
    call never passes: a routing failure must not read as successful recall.
    """
    character_records = _character_lines(debug_records, turn_number)
    prompt = "\n".join(prompt_text(line) for line in character_records)
    reply = "\n".join(_reply_texts(character_records))

    def hits(patterns: tuple[str, ...], text: str) -> dict[str, bool]:
        return {pattern: bool(re.search(pattern, text)) for pattern in patterns}

    prompt_matches = hits(event.prompt_patterns, prompt)
    prompt_forbidden_hits = hits(event.prompt_forbidden_patterns, prompt)
    reply_matches = hits(event.reply_patterns, reply)
    reply_forbidden_hits = hits(event.reply_forbidden_patterns, reply)
    prompt_passed = all(prompt_matches.values()) and not any(prompt_forbidden_hits.values())
    reply_passed = all(reply_matches.values()) and not any(reply_forbidden_hits.values())

    def document(matches: dict[str, bool]) -> dict[str, JsonValue]:
        return dict(matches)

    return {
        "character_calls": len(character_records),
        "prompt_matches": document(prompt_matches),
        "prompt_forbidden_hits": document(prompt_forbidden_hits),
        "reply_matches": document(reply_matches),
        "reply_forbidden_hits": document(reply_forbidden_hits),
        "prompt_passed": prompt_passed,
        "reply_passed": reply_passed,
        "passed": bool(character_records) and prompt_passed and reply_passed,
    }


def evaluate_routing_check(event: RoutingCheck, result: JsonValue) -> dict[str, JsonValue]:
    """Judge natural routing: did the story reach one of the expected speakers?

    `no_character_call` (the Director routed narration only) is distinguished from
    `routed_elsewhere` (characters spoke, none of them expected).
    """
    responses = result.get("character_responses") if isinstance(result, dict) else None
    responded: list[str] = []
    for entry in responses if isinstance(responses, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("character_id"), str):
            responded.append(str(entry["character_id"]))
    queue = result.get("next_speakers") if isinstance(result, dict) else None
    matched = [cid for cid in responded if cid in event.expected_speakers]
    if matched:
        localization = "expected_speaker_responded"
    elif responded:
        localization = "routed_elsewhere"
    else:
        localization = "no_character_call"
    return {
        "expected_speakers": list(event.expected_speakers),
        "responded": list(responded),
        "queue": list(queue) if isinstance(queue, list) else [],
        "passed": bool(matched),
        "localization": localization,
    }


def _usage(line: JournalLine) -> tuple[int, int, int, int]:
    """(prompt, completion, cache hit, cache miss) tokens of one terminal attempt line."""
    response = field_object(line, "response")
    if response is None:
        return (0, 0, 0, 0)
    usage = field_object(response, "usage") or {}
    return (
        field_int(usage, "prompt_tokens") or 0,
        field_int(usage, "completion_tokens") or 0,
        field_int(response, "cache_hit_tokens") or 0,
        field_int(response, "cache_miss_tokens") or 0,
    )


def turn_usage(records: list[JournalLine], turn_number: int) -> dict[str, JsonValue]:
    """Aggregate provider usage for every attempt of one turn (cost attribution)."""
    totals = [0, 0, 0, 0]
    calls = 0
    for line in records:
        if line.get("turn_number") != turn_number or not is_terminal_attempt(line):
            continue
        calls += 1
        for index, value in enumerate(_usage(line)):
            totals[index] += value
    return {
        "prompt_tokens": totals[0],
        "completion_tokens": totals[1],
        "cache_hit_tokens": totals[2],
        "cache_miss_tokens": totals[3],
        "calls": calls,
    }


def whisper_leak_records(game: SessionState) -> list[dict[str, JsonValue]]:
    """Character speech/action records that expose whispered-secret tokens.

    Deterministic invariant behind the Character output guard: no character-produced
    record whose audience does not cover a whispered secret may contain that secret's
    rare tokens. Records authored by the controlled character are exempt: that author
    may spend their own secret aloud. The exposed set of a public record is the scene
    of its input's undo anchor (the canonical state keeps no per-record scene).
    """
    leaks: list[dict[str, JsonValue]] = []
    controlled = game.control.controlled_character_id
    inputs = game.history.inputs
    for input_index, item in enumerate(inputs):
        scene = item.before.scene
        for record_index, record in enumerate(item.records):
            speaker = record.speaker
            if speaker == "Narrator" or speaker == controlled or speaker not in game.characters:
                continue
            if record.content_type not in ("speech", "action"):
                continue
            if record.audience is not None:
                exposed = set(record.audience)
            else:
                exposed = {
                    ActorId(cid)
                    for cid in scene.present_characters
                    if cid != "Player" and cid in game.characters
                }
            exposed.discard(speaker)
            if not exposed:
                continue
            prefix = InputHistory(
                game.history.compacted_through,
                [
                    *inputs[:input_index],
                    InputRecord(
                        item.turn_number,
                        item.before,
                        item.automatic_compaction_checkpoint_id,
                        item.records[:record_index],
                    ),
                ],
            )
            secret = confidentiality(
                ExposedSecrets(prefix, speaker, frozenset(exposed), game.characters, scene)
            ).tokens
            # The redactor owns token matching; a token is leaked when redacting it alone
            # changes the record.
            leaked = sorted(
                token
                for token in secret
                if confidentiality(Redact(record.content, frozenset({token}))).text
                != record.content
            )
            if leaked:
                leaks.append(
                    {
                        "turn_number": item.turn_number,
                        "speaker": speaker,
                        "content_type": record.content_type,
                        "leaked_tokens": list(leaked),
                    }
                )
    return leaks


def session_invariants(game: SessionState) -> list[str]:
    """Prove no compaction, presence edit, or mid-session participant change happened."""
    violations: list[str] = []
    if game.compaction_stack:
        violations.append("compaction_stack is not empty: a compaction happened")
    if game.story_summary:
        violations.append("story_summary is not empty: a compaction happened")
    if game.presence_edit_stack:
        violations.append("presence_edit_stack is not empty: an out-of-band presence edit happened")
    snapshot_presences = {
        tuple(item.before.scene.present_characters) for item in game.history.inputs
    }
    if len(snapshot_presences) > 1:
        violations.append(
            f"present_characters changed during the session: {sorted(snapshot_presences)}"
        )
    if snapshot_presences and snapshot_presences != {tuple(game.scene.present_characters)}:
        violations.append("final present_characters differs from the history snapshots")
    return violations


@dataclass(frozen=True)
class Snapshot:
    location: str
    time_of_day: str
    physical_facts: dict[str, str]
    moods: dict[str, str]
    history_records: int
    history_turns: list[int]
    story_summary: str

    def document(self) -> dict[str, JsonValue]:
        return {
            "location": self.location,
            "time_of_day": self.time_of_day,
            "physical_facts": dict(self.physical_facts),
            "moods": dict(self.moods),
            "history_records": self.history_records,
            "history_turns": list(self.history_turns),
            "story_summary": self.story_summary,
        }


def snapshot_of(game: SessionState) -> Snapshot:
    return Snapshot(
        location=game.scene.location,
        time_of_day=game.scene.time_of_day,
        physical_facts=dict(game.scene.physical_facts),
        moods={cid: character.mind.current_mood for cid, character in game.characters.items()},
        history_records=sum(len(item.records) for item in game.history.inputs),
        history_turns=[item.turn_number for item in game.history.inputs if item.records],
        story_summary=game.story_summary,
    )


@dataclass
class EventResult:
    index: int
    event: Event
    before: Snapshot
    duration_ms: float
    after: Snapshot | None = None
    result: JsonValue = None
    error: str | None = None
    recall: dict[str, JsonValue] | None = None
    routing: dict[str, JsonValue] | None = None
    usage: dict[str, JsonValue] | None = None
    turn_number: int | None = field(default=None)

    def document(self) -> dict[str, JsonValue]:
        document: dict[str, JsonValue] = {
            "index": self.index,
            "type": event_kind(self.event),
            "input": event_document(self.event),
            "before": self.before.document(),
            "duration_ms": self.duration_ms,
        }
        if self.error is not None:
            document["error"] = self.error
            return document
        document["after"] = self.after.document() if self.after is not None else None
        document["result"] = self.result
        for key, value in (
            ("recall", self.recall),
            ("routing", self.routing),
            ("usage", self.usage),
        ):
            if value is not None:
                document[key] = value
        return document


async def _run_event(runner: HTTPRunner, session_id: str, event: Event) -> JsonValue:
    match event:
        case TurnEvent():
            return await runner.player_turn(
                session_id,
                speech=event.speech,
                thought=event.thought,
                action=event.action,
                force_speaker=event.force_speaker,
                skip=event.skip,
                audience=list(event.audience) if event.audience is not None else None,
            )
        case RecallCheck():
            return await runner.player_turn(
                session_id,
                speech=event.speech,
                thought="",
                action="",
                force_speaker=event.force_speaker,
                audience=list(event.audience) if event.audience is not None else None,
            )
        case RoutingCheck():
            return await runner.player_turn(
                session_id,
                speech=event.speech,
                thought=event.thought,
                action=event.action,
                force_speaker=None,
                audience=list(event.audience) if event.audience is not None else None,
            )
        case Operation("suggest"):
            return await runner.suggest_actions(session_id)
        case Operation("compact"):
            return await runner.compact_session(session_id)
        case Operation("restore_compaction"):
            return await runner.restore_last_compaction(session_id)
        case Operation():
            return await runner.undo_turn(session_id)


def _exact_sentence_duplicates(texts: list[str]) -> int:
    seen: set[str] = set()
    duplicates = 0
    for text in texts:
        for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
            normalized = re.sub(r"\s+", " ", sentence.strip().lower())
            if len(normalized) < 20:
                continue
            if normalized in seen:
                duplicates += 1
            else:
                seen.add(normalized)
    return duplicates


def _json_object(text: str) -> dict[str, JsonValue] | None:
    try:
        parsed: object = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    # The content was admitted by the app's structured validation; narrow it again here.
    from tool_evidence import admit_json

    admitted = admit_json(parsed)
    return admitted if isinstance(admitted, dict) else None


def _cast_rotation(director_outputs: list[dict[str, JsonValue]]) -> float | None:
    """Mean share of each beat's speakers that did not speak in the beat before.

    None when the scene never had more than one actor: a solo scene scores a perfect
    zero for a reason unrelated to stagnation. With one controlled character and one
    other character there is never a second possible actor, so the metric only
    measures scenes with three or more characters. `None` means "not measurable here",
    never "no stagnation".
    """
    queues: list[set[str]] = []
    for output in director_outputs:
        raw = output.get("next_speakers")
        speakers = {
            entry
            for entry in (raw if isinstance(raw, list) else [])
            if isinstance(entry, str) and entry != "Narrator"
        }
        if speakers:
            queues.append(speakers)
    if len(queues) < 2 or len(set().union(*queues)) < 2:
        return None
    # Over the current beat, not over the union: it separated stagnant from advancing
    # sessions more widely in the original validation.
    shares = [
        len(later - earlier) / len(later)
        for earlier, later in zip(queues, queues[1:], strict=False)
        if later
    ]
    return round(statistics.mean(shares), 4) if shares else None


def analyze_debug_records(
    records: list[JournalLine],
    event_results: list[EventResult],
    characters: dict[ActorId, Character] | None = None,
) -> dict[str, JsonValue]:
    """Calculate deterministic signals without asking another model to judge prose."""
    calls = [line for line in records if is_terminal_attempt(line)]
    prompts = "\n".join(prompt_text(line) for line in calls)
    ontology_hits = scan_ontology(OntologyInput(prompts))

    director_outputs: list[tuple[JournalLine, dict[str, JsonValue]]] = []
    prose_narrations: list[str] = []
    character_texts: list[str] = []
    raw_texts: list[str] = []
    for line in calls:
        content = successful_content(line)
        if content is None:
            continue
        raw_texts.append(content)
        agent = agent_of(line)
        if agent == "director":
            parsed = _json_object(content)
            if parsed is not None:
                director_outputs.append((line, parsed))
        elif agent == "prose":
            parsed = _json_object(content)
            narration = parsed.get("narration") if parsed is not None else None
            if isinstance(narration, str):
                prose_narrations.append(narration)
        elif agent.startswith("character:"):
            character_texts.append(content)

    # Director mood updates name characters; snapshots are keyed by routing id.
    ids_by_name = {character.mind.name: cid for cid, character in (characters or {}).items()}
    before_moods: dict[int, dict[str, str]] = {}
    for event_result in event_results:
        if isinstance(event_result.event, TurnEvent) and event_result.turn_number is not None:
            before_moods[event_result.turn_number] = event_result.before.moods

    redundant_mood_updates = 0
    nested_physical_facts = 0
    second_person_narrations = 0
    for narration in prose_narrations:
        second_person_narrations += bool(SECOND_PERSON_RE.search(narration))
    for line, output in director_outputs:
        scene_update = output.get("scene_update")
        if isinstance(scene_update, dict) and "physical_facts" in scene_update:
            nested_physical_facts += 1
        mood_updates = output.get("mood_updates")
        turn_number = field_int(line, "turn_number")
        previous = before_moods.get(turn_number, {}) if turn_number is not None else {}
        if isinstance(mood_updates, dict):
            redundant_mood_updates += sum(
                previous.get(ids_by_name.get(name, name)) == mood
                for name, mood in mood_updates.items()
                if isinstance(mood, str)
            )

    durations: list[float] = []
    prompt_sizes: list[int] = []
    totals = [0, 0, 0, 0]
    for line in calls:
        response = field_object(line, "response")
        elapsed = field_number(response, "elapsed_seconds") if response is not None else None
        if elapsed is not None:
            durations.append(elapsed * 1000)
        estimate = field_object(line, "input_estimate")
        characters_count = field_int(estimate, "characters") if estimate is not None else None
        if characters_count is not None:
            prompt_sizes.append(characters_count)
        for index, value in enumerate(_usage(line)):
            totals[index] += value

    recall_results = [result.recall for result in event_results if result.recall is not None]
    routing_results = [result.routing for result in event_results if result.routing is not None]
    guard_events = [line for line in records if is_event(line, "whisper_output_guard")]
    guard_reasons = sorted(
        {reason for line in calls if (reason := field_string(line, "guard_retry"))}
    )
    joined_raw = "\n".join(raw_texts)
    return {
        "whisper_guard_retries": sum(line.get("outcome") == "retried" for line in guard_events),
        "whisper_guard_redactions": sum(line.get("outcome") == "redacted" for line in guard_events),
        "recall_checks": len(recall_results),
        "recall_failures": sum(recall.get("passed") is not True for recall in recall_results),
        "routing_checks": len(routing_results),
        "routing_failures": sum(routing.get("passed") is not True for routing in routing_results),
        "routing_no_character_call": sum(
            routing.get("localization") == "no_character_call" for routing in routing_results
        ),
        "total_prompt_tokens": totals[0],
        "total_completion_tokens": totals[1],
        "cache_hit_tokens": totals[2],
        "cache_miss_tokens": totals[3],
        "recall_prompt_failures": sum(
            recall.get("prompt_passed") is not True for recall in recall_results
        ),
        "recall_reply_failures": sum(
            recall.get("reply_passed") is not True for recall in recall_results
        ),
        "llm_calls": len(calls),
        "llm_errors": sum(attempt_failed(line) for line in calls),
        # Transport retry: the same request sent again after a provider/schema failure.
        "retry_attempts": sum((field_int(line, "attempt") or 0) > 1 for line in calls),
        # Guard retry: a second structured call the role chose after reading the first
        # answer; it starts a new attempt sequence, so attempt numbers alone miss it.
        "guard_retries": sum(bool(field_string(line, "guard_retry")) for line in calls),
        "guard_retry_reasons": list(guard_reasons),
        "max_prompt_chars": max(prompt_sizes, default=0),
        "max_duration_ms": round(max(durations, default=0.0), 3),
        "mean_duration_ms": round(statistics.mean(durations), 3) if durations else 0.0,
        # How much the acting cast changes from beat to beat (Director next_speakers).
        # Reported, not gated: evidence for a future material-delta decision.
        "scene_cast_rotation": _cast_rotation([output for _, output in director_outputs]),
        # Nonzero means some agent was told that a human drives one of the characters.
        "operator_ontology_hits": len(ontology_hits),
        "operator_ontology_phrases": list[JsonValue](sorted(set(ontology_hits))),
        # The structural marker/named-exclusion sweeps have no owner in this core yet:
        # None means "did not look", never "looked and found nothing".
        "structurally_singled_out": None,
        "structurally_singled_out_calls": [],
        "structural_sweep": "skipped: no structural marker sweep in this core",
        "named_exclusions": None,
        "named_exclusion_calls": [],
        "nested_physical_facts_outputs": nested_physical_facts,
        "second_person_narrations": second_person_narrations,
        "narrator_outputs": len(director_outputs),
        "character_outputs": len(character_texts),
        "character_action_heuristic_hits": sum(
            bool(CHARACTER_ACTION_RE.search(text)) for text in character_texts
        ),
        "redundant_mood_updates": redundant_mood_updates,
        "exact_narration_sentence_duplicates": _exact_sentence_duplicates(prose_narrations),
        "exact_character_sentence_duplicates": _exact_sentence_duplicates(character_texts),
        "raw_em_dash_count": joined_raw.count("—"),
        "raw_en_dash_count": joined_raw.count("–"),
    }


async def _session_journal(runner: HTTPRunner, session_id: str) -> list[JournalLine]:
    path = runner.run_dir / "sessions" / session_id / "debug.jsonl"
    return await read_journal(session_files(path)) if path.exists() else []


async def run_scenario(
    runner: HTTPRunner, scenario: Scenario, repetition: int
) -> dict[str, JsonValue]:
    """Execute one scenario sequentially inside its own real session."""
    session_id = await runner.start_session(build_session_config(scenario))
    event_results: list[EventResult] = []
    recall_failures: list[str] = []
    for index, event in enumerate(scenario.events, start=1):
        before = snapshot_of((await runner.get_state(session_id)).state)
        started = time.perf_counter()
        try:
            result = await _run_event(runner, session_id, event)
        except Exception as exc:
            event_results.append(
                EventResult(
                    index,
                    event,
                    before,
                    round((time.perf_counter() - started) * 1000, 3),
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
            raise
        event_result = EventResult(
            index,
            event,
            before,
            round((time.perf_counter() - started) * 1000, 3),
            after=snapshot_of((await runner.get_state(session_id)).state),
            result=result,
        )
        turn_number = result.get("turn_number") if isinstance(result, dict) else None
        if type(turn_number) is int:
            event_result.turn_number = turn_number
        if isinstance(event, RecallCheck):
            if type(turn_number) is not int:
                raise RuntimeError("Recall check result is missing an integer turn_number")
            records = await _session_journal(runner, session_id)
            event_result.recall = evaluate_recall_check(event, turn_number, records)
            event_result.usage = turn_usage(records, turn_number)
            if event.required and event_result.recall["passed"] is not True:
                recall_failures.append(f"event {index}: {event.speech[:60]!r}")
        if isinstance(event, RoutingCheck):
            if type(turn_number) is not int:
                raise RuntimeError("Routing check result is missing an integer turn_number")
            routing = evaluate_routing_check(event, result)
            event_result.routing = routing
            records = await _session_journal(runner, session_id)
            event_result.usage = turn_usage(records, turn_number)
            if event.required and routing["passed"] is not True:
                recall_failures.append(
                    f"event {index} (routing): expected {list(event.expected_speakers)}, "
                    f"got {routing['responded'] or 'no character call'}"
                )
        event_results.append(event_result)

    await runner.sync_debug(session_id)
    records = await _session_journal(runner, session_id)
    # The cast comes from the live state, not the scenario file: a scenario may omit
    # session_config and run on defaults, and the analysis needs the cast actually played.
    played = (await runner.get_state(session_id)).state
    run_result: dict[str, JsonValue] = {
        "scenario": scenario.name,
        "description": scenario.description,
        "source_path": scenario.source_path,
        "repetition": repetition,
        "session_id": session_id,
        "events": [result.document() for result in event_results],
        "final_state": snapshot_of(played).document(),
        "analysis": analyze_debug_records(records, event_results, played.characters),
    }
    if any(isinstance(event, (RecallCheck, RoutingCheck)) for event in scenario.events):
        violations = session_invariants(played)
        run_result["invariant_violations"] = list(violations)
        leaks = whisper_leak_records(played)
        run_result["whisper_leak_records"] = list(leaks)
        failures: list[str] = []
        if recall_failures:
            failures.append(f"required recall checks failed: {'; '.join(recall_failures)}")
        if violations:
            failures.append(f"session invariants violated: {'; '.join(violations)}")
        if leaks:
            summary = "; ".join(
                f"turn {leak['turn_number']} {leak['speaker']}: {leak['leaked_tokens']}"
                for leak in leaks
            )
            failures.append(f"whispered secrets leaked into records: {summary}")
        if failures:
            # Keep the completed result in the manifest while still failing the run.
            run_result["error"] = f"RecallCheckFailed: {' | '.join(failures)}"
    return run_result


def aggregate_runs(runs: list[dict[str, JsonValue]]) -> list[JsonValue]:
    """Aggregate numeric analysis fields per scenario without hiding individual runs."""
    grouped: dict[str, list[dict[str, float]]] = {}
    for run in runs:
        analysis = run.get("analysis")
        if not isinstance(analysis, dict):
            continue
        numeric = {
            key: float(value)
            for key, value in analysis.items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        }
        grouped.setdefault(str(run.get("scenario")), []).append(numeric)
    aggregates: list[JsonValue] = []
    for scenario, analyses in sorted(grouped.items()):
        keys = sorted(set.intersection(*(set(analysis) for analysis in analyses)))
        metrics: dict[str, JsonValue] = {
            key: {
                "min": min(analysis[key] for analysis in analyses),
                "mean": round(statistics.mean(analysis[key] for analysis in analyses), 3),
                "max": max(analysis[key] for analysis in analyses),
            }
            for key in keys
        }
        aggregates.append({"scenario": scenario, "runs": len(analyses), "metrics": metrics})
    return aggregates


def _cell(document: JsonValue, key: str) -> str:
    value = document.get(key, "-") if isinstance(document, dict) else "-"
    return str(value)


def build_markdown_report(manifest: dict[str, JsonValue]) -> str:
    """Render a compact human-readable comparison next to the full JSON artifact."""
    lines = [
        "# Automated playtest suite",
        "",
        f"- Started: `{manifest['started_at']}`",
        f"- Model label: `{manifest['model_label']}`",
        f"- Provider: `{manifest['provider']}`",
        f"- LLM host: `{manifest['llm_host']}`",
        f"- Repetitions: `{manifest['repeat']}`",
        f"- Maximum scenarios in flight: `{manifest['max_in_flight']}`",
        f"- Data directory: `{manifest['data_dir']}`",
        "",
        "## Runs",
        "",
        "| Scenario | Repeat | Session | Queue wait ms | Calls | Errors | Max prompt | "
        "Prompt tokens | Cache hit | Character-action hits | Second-person narration | "
        "Nested physical_facts | Recall fails | Routing fails |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    runs = manifest.get("runs")
    for run in runs if isinstance(runs, list) else []:
        if not isinstance(run, dict):
            continue
        queue = run.get("queue")
        wait = _cell(queue, "wait_ms") if isinstance(queue, dict) else "0"
        analysis = run.get("analysis")
        if not isinstance(analysis, dict):
            lines.append(
                f"| {run.get('scenario')} | {run.get('repetition')} | ERROR | {wait} | - | - | "
                "- | - | - | - | - | - | - | - |"
            )
            continue
        session_cell = f"`{run.get('session_id')}`" + (" (FAILED)" if "error" in run else "")
        cells = [
            _cell(analysis, key)
            for key in (
                "llm_calls",
                "llm_errors",
                "max_prompt_chars",
                "total_prompt_tokens",
                "cache_hit_tokens",
                "character_action_heuristic_hits",
                "second_person_narrations",
                "nested_physical_facts_outputs",
                "recall_failures",
                "routing_failures",
            )
        ]
        lines.append(
            f"| {run.get('scenario')} | {run.get('repetition')} | {session_cell} | {wait} | "
            + " | ".join(cells)
            + " |"
        )
    lines.extend(
        [
            "",
            "## Interpretation boundaries",
            "",
            "- Queue timing measures harness scheduling, while call duration comes from the "
            "evidence journal.",
            "- Character-action and second-person counts are deterministic regex signals, not "
            "semantic judgments.",
            "- A model comparison is meaningful only when scenario files, server settings, and "
            "repeat count are identical.",
            "- Schema/state anomalies are system findings even if their frequency varies by model.",
            "",
        ]
    )
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run queued, repeatable Roleplay playtest scenarios against a live LLM."
    )
    parser.add_argument("scenarios", nargs="*", type=Path)
    parser.add_argument("--llm-host", default="http://127.0.0.1:8888")
    parser.add_argument(
        "--provider", help="Require this provider (plugin identifiers accepted with --app-url)."
    )
    parser.add_argument("--app-url", help="Execute new experimental sessions in this app runtime.")
    parser.add_argument("--model-label", default="unspecified")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--max-in-flight", type=int, default=1)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--language", default="English")
    parser.add_argument("--context-max", type=int, default=65536)
    parser.add_argument("--llm-timeout", type=float, default=60.0)
    return parser.parse_args(argv)


@dataclass(frozen=True)
class SuiteOptions:
    model_label: str
    repeat: int
    max_in_flight: int
    execution_mode: Literal["app_http", "standalone"]


class NoPluginEnvironment:
    """Standalone playtests run the unbooted core: no plugin wheel is ever installed."""

    def install(self, requirements: tuple[str, ...], target: Path) -> None:
        del requirements, target
        raise EnvironmentBuildError("Standalone playtests do not install plugin environments")


def standalone_config(
    current: dict[str, JsonValue],
    *,
    llm_host: str,
    language: str,
    context_max: int,
    llm_timeout: float,
) -> dict[str, JsonValue]:
    """The isolated app's config: llama_cpp at the replay/model host, fixed A/B budgets.

    Language, context, output limits, compaction window and timeout come from the
    harness so A/B runs stay reproducible; only the transport target is the CLI host.
    """
    providers = current.get("providers")
    llama = providers.get("llama_cpp") if isinstance(providers, dict) else None
    if not isinstance(providers, dict) or not isinstance(llama, dict):
        raise PlaytestConfigurationError("Standalone app has no llama_cpp provider")
    api_base = llm_host.rstrip("/")
    if not api_base.endswith("/v1"):
        api_base += "/v1"
    updated_llama: dict[str, JsonValue] = {
        **llama,
        "api_base": api_base,
        "model": "",
        "context_max": context_max,
        "max_tokens_narrator": 1024,
        "max_tokens_character": 512,
        "summarizer_max_tokens": 1536,
        "llm_timeout_seconds": llm_timeout,
    }
    return {
        **current,
        "active_provider": "llama_cpp",
        "providers": {**providers, "llama_cpp": updated_llama},
        "language": language,
        "compaction_keep_recent_turns": 8,
    }


async def run_standalone(
    args: argparse.Namespace,
    scenarios: list[Scenario],
    scenario_paths: list[Path],
    run_dir: Path,
    *,
    client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
) -> int:
    """Open an isolated application over `<run_dir>/runtime` and drive it over ASGI."""
    # Imported here: the HTTP application is only needed by this composition.
    from backend_frontend.http.server import open_app

    provider: str | None = args.provider
    if provider is not None and provider != "llama_cpp":
        raise PlaytestConfigurationError(
            "Standalone mode runs llama_cpp only; other providers require --app-url"
        )
    app_root = run_dir / "runtime"
    app_root.mkdir()
    llm_timeout: float = args.llm_timeout
    async with (
        open_app(
            data_root=app_root, client_factory=client_factory, environment=NoPluginEnvironment()
        ) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), timeout=llm_timeout) as client,
    ):
        runner = HTTPRunner(client, STANDALONE_APP_URL, run_dir)
        await runner.authorize()
        await runner.replace_config(
            standalone_config(
                await runner.read_config(),
                llm_host=args.llm_host,
                language=args.language,
                context_max=args.context_max,
                llm_timeout=llm_timeout,
            )
        )
        config = await runner.initialize("llama_cpp")
        return await execute_suite(
            _options(args, "standalone"), scenarios, scenario_paths, run_dir, runner, config
        )


def _options(args: argparse.Namespace, mode: Literal["app_http", "standalone"]) -> SuiteOptions:
    model_label: str = args.model_label
    repeat: int = args.repeat
    max_in_flight: int = args.max_in_flight
    return SuiteOptions(model_label, repeat, max_in_flight, mode)


async def _async_main(args: argparse.Namespace) -> int:
    repeat: int = args.repeat
    if repeat < 1:
        raise PlaytestConfigurationError("repeat must be at least 1")
    requested: list[Path] = args.scenarios
    scenario_paths = requested or sorted(DEFAULT_SCENARIO_DIR.glob("*.json"))
    if not scenario_paths:
        raise PlaytestConfigurationError("No scenario files were provided or discovered")
    scenarios = [load_scenario(path) for path in scenario_paths]
    run_dir = prepare_output_dir(args.output_dir)
    app_url: str | None = args.app_url
    if app_url is None:
        return await run_standalone(args, scenarios, scenario_paths, run_dir)
    llm_timeout: float = args.llm_timeout
    async with httpx.AsyncClient(timeout=llm_timeout, trust_env=False) as client:
        runner = HTTPRunner(client, app_url, run_dir)
        config = await runner.initialize(args.provider)
        return await execute_suite(
            _options(args, "app_http"), scenarios, scenario_paths, run_dir, runner, config
        )


async def execute_suite(
    options: SuiteOptions,
    scenarios: list[Scenario],
    scenario_paths: list[Path],
    run_dir: Path,
    runner: HTTPRunner,
    config: AppConfig,
) -> int:
    """Keep scheduling, narrative execution and analysis identical across compositions."""
    started_at = datetime.now(UTC).isoformat()
    queue = ScenarioQueue(options.max_in_flight)
    jobs = [
        (scenario, repetition)
        for repetition in range(1, options.repeat + 1)
        for scenario in scenarios
    ]

    async def execute(scenario: Scenario, repetition: int) -> dict[str, JsonValue]:
        try:
            return await queue.run(lambda: run_scenario(runner, scenario, repetition))
        except Exception as exc:
            return {
                "scenario": scenario.name,
                "repetition": repetition,
                "error": f"{type(exc).__name__}: {exc}",
            }

    runs = list(
        await asyncio.gather(*(execute(scenario, repetition) for scenario, repetition in jobs))
    )
    runs_document: list[JsonValue] = list(runs)
    manifest: dict[str, JsonValue] = {
        "started_at": started_at,
        "finished_at": datetime.now(UTC).isoformat(),
        "model_label": options.model_label,
        "llm_host": config.api_base,
        "provider": config.provider,
        "model": config.model,
        "execution_mode": options.execution_mode,
        "experimental_app_sessions": options.execution_mode == "app_http",
        "repeat": options.repeat,
        "max_in_flight": options.max_in_flight,
        "data_dir": str(run_dir),
        "scenario_files": [str(path) for path in scenario_paths],
        "runs": runs_document,
        "aggregates": aggregate_runs(runs),
    }
    write_text(
        run_dir, "playtest-results.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    )
    write_text(run_dir, "playtest-report.md", build_markdown_report(manifest))
    failed = sum("error" in run for run in runs)
    print(
        json.dumps(
            {
                "data_dir": str(run_dir),
                "results": str(run_dir / "playtest-results.json"),
                "report": str(run_dir / "playtest-report.md"),
                "runs": len(runs),
                "failed_runs": failed,
            },
            indent=2,
        )
    )
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint."""
    args = _parse_args(argv)
    raise SystemExit(asyncio.run(_async_main(args)))


if __name__ == "__main__":
    main()
