"""Recreate a recorded Roleplay session through the real HTTP API and compare outputs.

Inputs come only from the journal's `turn_input` event lines (exact speech, thought,
action, force_speaker, event, skip); prompts are never parsed to infer them. The app
must run an isolated instance whose active `llama_cpp` provider points at
`tools/replay_llm.py`, which serves the source journal's accepted outputs in order.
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
import copy
import hashlib
import json
from dataclasses import dataclass
from uuid import uuid4

import httpx
from playtest_harness import prepare_output_dir
from playtest_http import HTTPRunner
from tool_evidence import (
    EvidenceError,
    admit_json,
    agent_of,
    field_object,
    is_event,
    read_journal,
    read_json_file,
    session_files,
    successful_content,
)

from backend_logic.llm.evidence.journal.contracts import JournalLine
from backend_logic.sessions.compaction.checkpoint.schema import CHECKPOINT_SCHEMA_VERSION
from backend_logic.sessions.compaction.checkpoint.wire import decode_checkpoint
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history_encode.run import run as encode_history
from backend_logic.storage.files import JsonValue


class ReplaySessionError(RuntimeError):
    """Raised when a recorded conversation cannot be reconstructed or replayed."""


@dataclass(frozen=True, slots=True)
class RecordedTurn:
    """One exact submitted input, as the turn input observer recorded it."""

    turn_number: int
    speech: str
    thought: str
    action: str
    force_speaker: str | None
    event: str = ""
    skip: bool = False


def load_json_object(path: Path) -> dict[str, JsonValue]:
    """Load one JSON object from disk with a useful error message."""
    try:
        value = read_json_file(path)
    except (OSError, ValueError) as exc:
        raise ReplaySessionError(f"Cannot load JSON object {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ReplaySessionError(f"Expected a JSON object in {path}")
    return value


async def load_debug_records(path: Path) -> list[JournalLine]:
    """Load one session journal (`<root>/sessions/<id>/debug.jsonl`) once."""
    try:
        return await read_journal(session_files(path))
    except (OSError, ValueError) as exc:
        raise ReplaySessionError(f"Cannot read debug journal {path}: {exc}") from exc


def successful_outputs(records: list[JournalLine]) -> list[JsonValue]:
    """Stable output fields of accepted attempts; timestamps, requests and errors ignored."""
    outputs: list[JsonValue] = []
    for line in records:
        content = successful_content(line)
        if content is None:
            continue
        outputs.append(
            {"turn_number": line.get("turn_number"), "agent": agent_of(line), "response": content}
        )
    return outputs


def build_recorded_turns_from_turn_inputs(records: list[JournalLine]) -> list[RecordedTurn]:
    """Recover exact turns from required `turn_input` event lines."""
    markers = [line for line in records if is_event(line, "turn_input")]
    if not markers:
        raise ReplaySessionError("Debug journal contains no turn_input markers")
    turns: list[RecordedTurn] = []
    seen_turns: set[int] = set()
    for marker in markers:
        turn_number = marker.get("turn_number")
        payload = field_object(marker, "input")
        if type(turn_number) is not int or payload is None:
            raise ReplaySessionError("Malformed turn_input marker")
        if turn_number in seen_turns:
            raise ReplaySessionError(f"Duplicate turn_input marker for turn {turn_number}")
        speech = payload.get("speech")
        thought = payload.get("thought")
        action = payload.get("action")
        force_speaker = payload.get("force_speaker")
        event = payload.get("event")
        skip = payload.get("skip")
        if (
            not isinstance(speech, str)
            or not isinstance(thought, str)
            or not isinstance(action, str)
            or (force_speaker is not None and not isinstance(force_speaker, str))
            or not isinstance(event, str)
            or not isinstance(skip, bool)
        ):
            raise ReplaySessionError(f"Malformed input payload for turn {turn_number}")
        turns.append(RecordedTurn(turn_number, speech, thought, action, force_speaker, event, skip))
        seen_turns.add(turn_number)
    return turns


def normalize_state(state: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Remove only per-run identifiers before deterministic state comparison."""
    normalized = copy.deepcopy(state)
    normalized.pop("session_id", None)
    normalized.pop("created_at", None)
    return normalized


def first_difference(expected: JsonValue, actual: JsonValue, path: str = "$") -> str | None:
    """Return the first structural difference between two JSON values."""
    if type(expected) is not type(actual):
        return f"{path}: expected type {type(expected).__name__}, got {type(actual).__name__}"
    if isinstance(expected, dict) and isinstance(actual, dict):
        if set(expected) != set(actual):
            return (
                f"{path}: missing keys {sorted(set(expected) - set(actual))}, "
                f"extra keys {sorted(set(actual) - set(expected))}"
            )
        for key in expected:
            difference = first_difference(expected[key], actual[key], f"{path}.{key}")
            if difference is not None:
                return difference
        return None
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            return f"{path}: expected {len(expected)} items, got {len(actual)}"
        for index, (left, right) in enumerate(zip(expected, actual, strict=True)):
            difference = first_difference(left, right, f"{path}[{index}]")
            if difference is not None:
                return difference
        return None
    if expected != actual:
        return f"{path}: expected {expected!r}, got {actual!r}"
    return None


def _history_hash(state: SessionState) -> str:
    return hashlib.sha256(encode_history(state.history).canonical_json).hexdigest()


def _summary_hash(summary: str) -> str:
    # The checkpoint codec's summary checksum: canonical JSON of the string.
    encoded = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def compare_checkpoint_input(
    checkpoint_document: JsonValue,
    before_compaction: SessionState,
    after_compaction: SessionState,
) -> str | None:
    """Compare the replay's before/after images with a source checkpoint's checksums."""
    try:
        checkpoint = decode_checkpoint(checkpoint_document, "$")
    except ValueError as exc:
        raise ReplaySessionError(f"Source checkpoint is not a current checkpoint: {exc}") from exc
    if checkpoint.schema_version != CHECKPOINT_SCHEMA_VERSION:
        raise ReplaySessionError(
            f"Source checkpoint must use schema_version {CHECKPOINT_SCHEMA_VERSION}"
        )
    recorded_history = hashlib.sha256(
        encode_history(checkpoint.before_history).canonical_json
    ).hexdigest()
    if recorded_history != checkpoint.before_history_hash:
        raise ReplaySessionError("Source checkpoint before_history checksum mismatch")
    if _summary_hash(checkpoint.before_story_summary) != checkpoint.before_story_summary_hash:
        raise ReplaySessionError("Source checkpoint before_story_summary checksum mismatch")
    actual = {
        "before_history_hash": _history_hash(before_compaction),
        "before_story_summary_hash": _summary_hash(before_compaction.story_summary),
        "after_history_hash": _history_hash(after_compaction),
        "after_story_summary_hash": _summary_hash(after_compaction.story_summary),
    }
    expected = {
        "before_history_hash": checkpoint.before_history_hash,
        "before_story_summary_hash": checkpoint.before_story_summary_hash,
        "after_history_hash": checkpoint.after_history_hash,
        "after_story_summary_hash": checkpoint.after_story_summary_hash,
    }
    for name, value in actual.items():
        if expected[name] != value:
            return f"Checkpoint {name} differs"
    return None


def inspect_turn_state(state: SessionState, expected_turn_number: int) -> dict[str, JsonValue]:
    """Validate and summarize the canonical state immediately after one submitted turn."""
    latest = state.history.current_turn_number
    if latest != expected_turn_number:
        raise ReplaySessionError(
            f"State drift after turn {expected_turn_number}: latest persisted turn is {latest!r}"
        )
    return {
        "turn_number": expected_turn_number,
        "history_records": sum(len(item.records) for item in state.history.inputs),
        "latest_persisted_turn": latest,
        "location": state.scene.location,
    }


async def _replay_request(client: httpx.AsyncClient, method: str, path: str) -> JsonValue:
    response = await client.request(method, path)
    if response.is_error:
        raise ReplaySessionError(f"{method} {path} returned {response.status_code}")
    try:
        return admit_json(response.json())
    except (ValueError, EvidenceError) as exc:
        raise ReplaySessionError(f"{method} {path} returned invalid JSON") from exc


async def replay_and_compare(
    *,
    app_client: httpx.AsyncClient,
    replay_client: httpx.AsyncClient,
    app_url: str,
    scenario: str,
    turns: list[RecordedTurn],
    source_records: list[JournalLine],
    source_checkpoint: JsonValue = None,
    source_final: dict[str, JsonValue] | None = None,
    run_dir: Path | None = None,
) -> dict[str, JsonValue]:
    """Drive all recorded turns, compact, and compare both states and output sequences."""
    if run_dir is None:
        run_dir = (
            Path(__file__).resolve().parents[1] / ".dumps" / "replays" / f"replay-{uuid4().hex}"
        )
    if ".dumps" not in run_dir.resolve().parts:
        raise ReplaySessionError("Replay artifacts must remain in a local .dumps directory")
    run_dir = prepare_output_dir(run_dir)
    await _replay_request(replay_client, "POST", "/replay/reset")
    owner = HTTPRunner(app_client, app_url, run_dir)
    await owner.initialize()
    session_id = await owner.start_session(
        {"scenario_name": scenario, "controlled_character_id": "C1"}
    )
    turn_states: list[JsonValue] = []
    for turn in turns:
        turn_result = await owner.player_turn(
            session_id,
            speech=turn.speech,
            thought=turn.thought,
            action=turn.action,
            force_speaker=turn.force_speaker,
            event=turn.event,
            skip=turn.skip,
        )
        actual_turn = turn_result.get("turn_number") if isinstance(turn_result, dict) else None
        if actual_turn != turn.turn_number:
            raise ReplaySessionError(
                f"Turn response drift at recorded turn {turn.turn_number}: "
                f"backend returned {actual_turn!r}"
            )
        turn_states.append(
            inspect_turn_state((await owner.get_state(session_id)).state, turn.turn_number)
        )

    before_compaction = (await owner.get_state(session_id)).state
    has_summarizer_output = any(
        isinstance(output, dict) and str(output.get("agent", "")).startswith("summarizer")
        for output in successful_outputs(source_records)
    )
    compact_result = await owner.compact_session(session_id) if has_summarizer_output else None
    after = await owner.get_state(session_id)
    before_difference = (
        compare_checkpoint_input(source_checkpoint, before_compaction, after.state)
        if source_checkpoint is not None
        else None
    )
    await owner.sync_debug(session_id)
    new_records = await load_debug_records(run_dir / "sessions" / session_id / "debug.jsonl")
    replay_status = await _replay_request(replay_client, "GET", "/replay/status")

    differences: dict[str, str | None] = {
        "outputs": first_difference(
            successful_outputs(source_records), successful_outputs(new_records)
        )
    }
    if source_checkpoint is not None:
        differences["before_compaction"] = before_difference
    if source_final is not None:
        differences["after_compaction"] = first_difference(
            normalize_state(source_final), normalize_state(after.document)
        )
    # Console reports must not echo private canonical fields or raw model outputs.
    reported: dict[str, JsonValue] = {
        name: f"{name} differs; inspect local replay artifacts" if difference is not None else None
        for name, difference in differences.items()
    }
    return {
        "session_id": session_id,
        "turns_replayed": len(turns),
        "turn_states": turn_states,
        "compact_result": compact_result,
        "replay_status": replay_status,
        "successful_outputs": len(successful_outputs(new_records)),
        "matches": all(value is None for value in differences.values()),
        "differences": reported,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Recreate a recorded Roleplay session through HTTP and compare artifacts."
    )
    parser.add_argument("source_log", type=Path, help="<root>/sessions/<id>/debug.jsonl")
    parser.add_argument(
        "--source-checkpoint", type=Path, help="Optional current compaction checkpoint JSON"
    )
    parser.add_argument("--source-final", type=Path, help="Optional expected final state JSON")
    parser.add_argument("--app-url", default="http://127.0.0.1:8889")
    parser.add_argument("--replay-url", default="http://127.0.0.1:8888")
    parser.add_argument("--scenario", default="thorn-lyra")
    parser.add_argument("--output-dir", type=Path, help="Fresh path under .dumps/")
    return parser.parse_args(argv)


async def _async_main(args: argparse.Namespace) -> int:
    source_log: Path = args.source_log
    checkpoint_path: Path | None = args.source_checkpoint
    final_path: Path | None = args.source_final
    app_url: str = args.app_url
    replay_url: str = args.replay_url
    source_records = await load_debug_records(source_log)
    turns = build_recorded_turns_from_turn_inputs(source_records)
    async with (
        httpx.AsyncClient(timeout=30.0) as app_client,
        httpx.AsyncClient(base_url=replay_url, timeout=10.0) as replay_client,
    ):
        result = await replay_and_compare(
            app_client=app_client,
            replay_client=replay_client,
            app_url=app_url,
            scenario=args.scenario,
            turns=turns,
            source_records=source_records,
            source_checkpoint=read_json_file(checkpoint_path) if checkpoint_path else None,
            source_final=load_json_object(final_path) if final_path else None,
            run_dir=args.output_dir,
        )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["matches"] is True else 1


def main() -> None:
    """Run the replay driver CLI."""
    raise SystemExit(asyncio.run(_async_main(_parse_args())))


if __name__ == "__main__":
    main()
