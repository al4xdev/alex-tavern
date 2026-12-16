"""Journal format 2 event lines: real port records -> JournalEvents -> file -> readers.

Each producer record is encoded under the source `_emit` envelope with the source
`agent` label the debug drawer dispatches on (turn_input, turn_input_effective, undo,
compact, ...). Events share the file, lock and readers with llm_attempt lines.
"""

import asyncio
from pathlib import Path

import pytest
from test_evidence_journal import _record

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.llm.evidence.journal.contracts import (
    JOURNAL_FORMAT_VERSION,
    journal_lock,
    journal_path,
)
from backend_logic.llm.evidence.journal.event.contracts import JournalBusyError
from backend_logic.llm.evidence.journal.event.observer import JournalEvents
from backend_logic.llm.evidence.journal.read.page.contracts import Input as PageInput
from backend_logic.llm.evidence.journal.read.page.run import run as read_page
from backend_logic.llm.evidence.journal.sink import JournalFactory
from backend_logic.roles.drive.contracts import DriveDecision
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.automatic.gate.contracts import Failure, StatusRecord
from backend_logic.sessions.start.contracts import ContractWarningRecord
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.turn.execute.contracts import (
    AutonomousBurstRecord,
    DirectorStageRecord,
    DriveSchedulerRecord,
    UnansweredPlayerRecord,
    WitnessClampRecord,
)
from backend_logic.sessions.turn.input.contracts import (
    EffectiveObservation,
    InputTexts,
    SubmittedObservation,
)
from backend_logic.sessions.undo.contracts import UndoRecord
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.resolution.contracts import StopReason

SID = SessionId("session")
NOW = "2026-12-01T00:00:00+00:00"


def _store(tmp_path: Path) -> FileStore:
    root = tmp_path / "data"
    root.mkdir(parents=True)
    return FileStore(root)


async def test_port_records_become_source_shaped_owner_private_lines(tmp_path: Path) -> None:
    store, locks = _store(tmp_path), LockRegistry()
    events = JournalEvents(store=store, locks=locks, recorded_at=lambda: NOW)
    sink = JournalFactory(recorded_at=lambda: NOW).bind(store=store, locks=locks)
    texts = InputTexts("Oi, Bruno.", "PRIVATE-THOUGHT", "", "")
    events.submitted(SubmittedObservation(SID, 4, texts, "C2", False))
    events.effective(EffectiveObservation(SID, 4, texts, "C2", False, ActorId("C2"), ("speech",)))
    await sink.append(SID, _record(agent="character", turn=4))
    events.record(UndoRecord(SID, 4, 3))
    events.record(
        StatusRecord(
            SID,
            5,
            "failed",
            EstimatedTokens(900),
            TokenCount(800),
            "Automatic compaction failed before commit.",
            Failure("RuntimeError", "<builtins.RuntimeError>"),
        )
    )
    events.record(ContractWarningRecord(SID, ("the player",)))
    sinks = events.as_turn_sinks()
    assert sinks.witness_clamp and sinks.autonomous_burst and sinks.director_stage
    assert sinks.drive_scheduler and sinks.unanswered_player
    assert sinks.on_whisper_guard and sinks.on_speech_drop and sinks.on_roteiro_decision
    sinks.witness_clamp.record(WitnessClampRecord(SID, 5, ActorId("C2"), 3, 1))
    sinks.autonomous_burst.record(AutonomousBurstRecord(SID, 5, 1, StopReason.NOTHING_ELIGIBLE, 5))
    sinks.director_stage.record(DirectorStageRecord(SID, 5, "generation", 12.5, None, 1, "ok", 2))
    sinks.drive_scheduler.record(
        DriveSchedulerRecord(SID, 5, DriveDecision(True, 0.25, 3, 0.1234), "seed-1")
    )
    sinks.unanswered_player.record(UnansweredPlayerRecord(SID, 5, 2))
    sinks.on_whisper_guard(SID, 5, ActorId("C2"), "redacted", ("segredo",), 2)
    sinks.on_speech_drop(SID, 5, ActorId("C2"), "echo", "repeated line")
    sinks.on_roteiro_decision(SID, 5, "maintain", "still valid", ("f1",), 3, ("e1",))

    page = await read_page(PageInput(SID, 0, 1000), store=store, locks=locks)
    lines = list(page.entries)
    assert [line["agent"] for line in lines] == [
        "turn_input",
        "turn_input_effective",
        "character",
        "undo",
        "compaction_status",
        "scenario_contract",
        "witness_clamp",
        "autonomous_burst",
        "director_stage",
        "drive_scheduler",
        "unanswered_player",
        "whisper_output_guard",
        "audible_speech_drop",
        "roteiro_replan",
    ]
    for line in lines:
        assert line["evidence_version"] == JOURNAL_FORMAT_VERSION == 2
        assert line["session_id"] == SID and line["ts"] == NOW
        assert line["classification"] == "owner_private"
    assert [line["kind"] for line in lines].count("llm_attempt") == 1
    submitted, effective = lines[0], lines[1]
    # Debug drawer reads e.input / e.effective_force_speaker / e.transformed_fields.
    assert submitted["input"] == {
        "speech": "Oi, Bruno.",
        "thought": "PRIVATE-THOUGHT",
        "action": "",
        "force_speaker": "C2",
        "event": "",
        "skip": False,
    }
    assert effective["effective_force_speaker"] == "C2"
    assert effective["transformed_fields"] == ["speech"]
    assert lines[3]["turn_number"] == 4 and lines[3]["removed_records"] == 3
    status = lines[4]
    assert status["error"] is None and status["error_type"] == "RuntimeError"
    assert status["estimated_context_tokens"] == 900 and status["threshold_tokens"] == 800
    assert lines[5]["turn_number"] == 0 and lines[5]["phrases"] == ["the player"]
    assert lines[6]["lost_share"] == 0.667
    assert lines[7]["stop_reason"] == "nothing_eligible"
    assert (lines[8]["stage"], lines[8]["status"], lines[8]["proposals"]) == ("generation", "ok", 2)
    assert {k: lines[9][k] for k in ("fired", "probability", "quiet_turns", "roll")} == {
        "fired": True,
        "probability": 0.25,
        "quiet_turns": 3,
        "roll": 0.1234,
    }
    assert lines[9]["event_seed"] == "seed-1"
    assert lines[10]["present_characters"] == 2
    assert lines[11]["leaked_tokens"] == ["segredo"] and lines[11]["attempt_number"] == 2
    assert (lines[12]["reason"], lines[12]["detail"]) == ("echo", "repeated line")
    assert lines[13]["front_ids"] == ["f1"] and lines[13]["evidence_event_ids"] == ["e1"]


async def test_event_write_refuses_a_held_journal_lock(tmp_path: Path) -> None:
    store, locks = _store(tmp_path), LockRegistry()
    events = JournalEvents(store=store, locks=locks, recorded_at=lambda: NOW)
    held = asyncio.Event()
    release = asyncio.Event()

    async def hold() -> None:
        async with journal_lock(locks, SID):
            held.set()
            await release.wait()

    holder = asyncio.create_task(hold())
    await held.wait()
    with pytest.raises(JournalBusyError):
        events.record(UndoRecord(SID, 1, 1))
    release.set()
    await holder
    assert not store.path(journal_path(SID)).exists()
    events.record(UndoRecord(SID, 1, 1))
    assert store.path(journal_path(SID)).read_bytes().count(b"\n") == 1
