import asyncio
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

import pytest
from reader_projection_fakes import projection_case
from session_state_fakes import install_decoder

from backend_logic.conversation.contracts import BoundaryError
from backend_logic.sessions.state.load import run as loading
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.input.contracts import (
    EffectiveObservation,
    InputContext,
    InputTexts,
    Submission,
    SubmittedObservation,
)
from backend_logic.sessions.turn.input.resolve import run as resolving
from backend_logic.sessions.turn.input.resolve.contracts import Input
from backend_logic.sessions.turn.input.resolve.pipeline import Pipe
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


@dataclass
class Observer:
    sequence: list[str]
    fail: Literal["raw", "effective"] | None = None
    raw: list[SubmittedObservation] = field(default_factory=list)
    effective_entries: list[EffectiveObservation] = field(default_factory=list)
    failure: RuntimeError = field(default_factory=lambda: RuntimeError("log fault"))

    def submitted(self, initial: SubmittedObservation) -> None:
        self.sequence.append("raw")
        self.raw.append(initial)
        if self.fail == "raw":
            raise self.failure

    def effective(self, initial: EffectiveObservation) -> None:
        self.sequence.append("effective")
        self.effective_entries.append(initial)
        if self.fail == "effective":
            raise self.failure


@dataclass
class Filter:
    sequence: list[str]
    locks: LockRegistry
    mode: Literal["normal", "erase", "throw", "cancel"] = "normal"
    contexts: list[InputContext] = field(default_factory=list)

    async def filter(self, initial: InputTexts, *, context: InputContext) -> InputTexts:
        assert self.locks.session(context.state.session_id).locked()
        self.contexts.append(context)
        self.sequence.append("filter")
        if self.mode == "erase":
            return replace(initial, event="")
        if self.mode == "throw":
            raise ValueError("private handler detail")
        if self.mode == "cancel":
            raise asyncio.CancelledError
        return replace(initial, speech=initial.speech.upper(), event=initial.event.upper())


@pytest.mark.parametrize("force", ["C2", "C1", "Narrator", "missing", None])
@pytest.mark.asyncio
async def test_checked_submission_real_load_filter_resolution_and_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    force: str | None,
) -> None:
    sample = projection_case("input", 7, "own-private").canonical
    baseline = deepcopy(sample.state)
    store = FileStore(tmp_path)
    store.write_json("sessions/input/state.json", sample.document)
    locks = LockRegistry()
    install_decoder(monkeypatch, (sample,), locks, asyncio.Event())
    sequence: list[str] = []
    observer = Observer(sequence)
    transform = Filter(sequence, locks)
    submission = Submission(
        InputTexts("hello", "", " ", "wind"), force, False, ("C2", "C1", "C2"), "decision0"
    )
    checked = checking.run(submission)
    assert not locks.session(sample.state.session_id).locked()
    async with locks.session(sample.state.session_id):
        loaded = loading.run(sample.state.session_id, store=store)
        assert loaded.state is not None
        result = await resolving.run(
            Input(loaded.state, 3, checked),
            input_filter=transform,
            observer=observer,
            new_operation_id=lambda: "input-op",
        )
        assert loaded.state == baseline
    assert sequence == ["raw", "filter", "effective"]
    assert result.texts == InputTexts("HELLO", "", " ", "WIND")
    assert result.routing.audience == (ActorId("C2"), ActorId("C1"))
    assert result.routing.requested_force_speaker == force
    assert result.effective_force_speaker == (None if force == "missing" else force)
    assert result.responding_to == "decision0"
    assert result.transformed_fields == ("speech",)  # Event changes are deliberately not marked.
    assert observer.raw[0].texts == submission.texts
    assert observer.effective_entries[0].texts == result.texts
    assert observer.effective_entries[0].requested_force_speaker == force
    assert not hasattr(observer.raw[0], "audience")
    assert not hasattr(observer.effective_entries[0], "responding_to")
    assert transform.contexts[0].operation_id == "input-op"
    assert transform.contexts[0].turn_number == 3  # Explicit owner-selected step, not revision7.
    assert store.read_json("sessions/input/state.json") == sample.document


@pytest.mark.parametrize(
    "texts,skip,valid",
    [
        (InputTexts(" ", "", "", ""), False, False),
        (InputTexts("x", "", "", ""), True, False),
        (InputTexts("", "", "", "event"), False, True),
        (InputTexts("", "", "", "event"), True, True),
        (InputTexts(" ", "", "", ""), True, True),
    ],
)
def test_prelock_submission_rules_keep_event_and_whitespace_semantics(
    texts: InputTexts,
    skip: bool,
    valid: bool,
) -> None:
    submission = Submission(texts, None, skip, None, None)
    if valid:
        assert checking.run(submission).submission is submission
    else:
        with pytest.raises(ValueError):
            checking.run(submission)


@pytest.mark.parametrize("invalid", ["unknown", "absent", "empty", "thought", "response", "skip"])
@pytest.mark.asyncio
async def test_session_admission_rejects_before_logs_or_filters(
    invalid: Literal["unknown", "absent", "empty", "thought", "response", "skip"],
) -> None:
    state = projection_case("input", 3, "own").canonical.state
    submission = Submission(InputTexts("hello", "", "", "wind"), None, False, ("C2",), None)
    if invalid == "unknown":
        submission = replace(submission, audience=("outsider",))
    elif invalid == "absent":
        state.scene.present_characters.remove(ActorId("C2"))
    elif invalid == "empty":
        submission = replace(submission, audience=())
    elif invalid == "thought":
        submission = replace(submission, texts=InputTexts("", "own", "", "wind"))
    elif invalid == "response":
        submission = replace(submission, responding_to="not-a-decision")
    else:
        submission = Submission(InputTexts("", "", "", "wind"), None, True, None, "decision0")
    checked = checking.run(submission)
    sequence: list[str] = []
    locks = LockRegistry()
    transform = Filter(sequence, locks)
    async with locks.session(state.session_id):
        with pytest.raises(ValueError):
            await resolving.run(
                Input(state, 3, checked),
                input_filter=transform,
                observer=Observer(sequence),
                new_operation_id=lambda: "unused",
            )
    assert sequence == [] and transform.contexts == []


@pytest.mark.parametrize("mode", ["erase", "throw", "cancel"])
@pytest.mark.asyncio
async def test_filter_failure_preserves_raw_evidence_and_never_retries(
    mode: Literal["erase", "throw", "cancel"],
) -> None:
    state = projection_case("input", 3, "own").canonical.state
    checked = checking.run(Submission(InputTexts("hello", "", "", "wind"), None, False, None, None))
    sequence: list[str] = []
    locks = LockRegistry()
    transform = Filter(sequence, locks, mode)
    observer = Observer(sequence)
    async with locks.session(state.session_id):
        if mode == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await resolving.run(
                    Input(state, 3, checked),
                    input_filter=transform,
                    observer=observer,
                    new_operation_id=lambda: "op",
                )
        else:
            with pytest.raises(BoundaryError) as caught:
                await resolving.run(
                    Input(state, 3, checked),
                    input_filter=transform,
                    observer=observer,
                    new_operation_id=lambda: "op",
                )
            assert caught.value.phase == "input" and caught.value.operation == "turn"
            assert caught.value.operation_id is None and not caught.value.committed
            assert "private" not in str(caught.value)
    assert sequence == ["raw", "filter"]
    assert len(transform.contexts) == 1
    assert len(observer.raw) == 1 and observer.effective_entries == []
    assert not locks.session(state.session_id).locked()


@pytest.mark.parametrize("fail", ["raw", "effective"])
@pytest.mark.asyncio
async def test_observer_failure_is_not_reclassified_as_transform_failure(
    fail: Literal["raw", "effective"],
) -> None:
    state = projection_case("input", 3, "own").canonical.state
    checked = checking.run(Submission(InputTexts("hello", "", "", "wind"), None, False, None, None))
    sequence: list[str] = []
    observer = Observer(sequence, fail)
    locks = LockRegistry()
    transform = Filter(sequence, locks)
    async with locks.session(state.session_id):
        with pytest.raises(RuntimeError) as caught:
            await resolving.run(
                Input(state, 3, checked),
                input_filter=transform,
                observer=observer,
                new_operation_id=lambda: "op",
            )
    assert caught.value is observer.failure
    assert sequence == (["raw"] if fail == "raw" else ["raw", "filter", "effective"])
    with pytest.raises(RuntimeError, match="effective observation"):
        Pipe.get(Input(state, 3, checked)).materialize()


@pytest.mark.asyncio
async def test_event_only_skip_transforms_without_claiming_a_changed_move() -> None:
    state = projection_case("input", 3, "own").canonical.state
    checked = checking.run(Submission(InputTexts("", "", "", "wind"), None, True, None, None))
    sequence: list[str] = []
    locks = LockRegistry()
    observer = Observer(sequence)
    async with locks.session(state.session_id):
        result = await resolving.run(
            Input(state, 3, checked),
            input_filter=Filter(sequence, locks),
            observer=observer,
            new_operation_id=lambda: "event-op",
        )
    assert result.texts.event == "WIND" and result.routing.skip
    assert result.transformed_fields == ()
    assert observer.raw[0].texts.event == "wind"
    assert observer.effective_entries[0].texts.event == "WIND"


@pytest.mark.asyncio
async def test_awaited_filter_remains_inside_caller_session_ownership() -> None:
    state = projection_case("input", 3, "own").canonical.state
    checked = checking.run(Submission(InputTexts("hello", "", "", "wind"), None, False, None, None))
    locks = LockRegistry()
    entered, release, waiting, acquired = (asyncio.Event() for _ in range(4))
    sequence: list[str] = []

    class GatedFilter(Filter):
        async def filter(self, initial: InputTexts, *, context: InputContext) -> InputTexts:
            entered.set()
            await release.wait()
            return await super().filter(initial, context=context)

    async def owner() -> None:
        async with locks.session(state.session_id):
            await resolving.run(
                Input(state, 3, checked),
                input_filter=GatedFilter(sequence, locks),
                observer=Observer(sequence),
                new_operation_id=lambda: "gated-op",
            )

    async def other() -> None:
        waiting.set()
        async with locks.session(state.session_id):
            acquired.set()

    owner_task = asyncio.create_task(owner())
    contender = None
    try:
        await entered.wait()
        contender = asyncio.create_task(other())
        await waiting.wait()
        assert not acquired.is_set() and sequence == ["raw"]
        release.set()
        await owner_task
        await contender
        assert acquired.is_set() and sequence == ["raw", "filter", "effective"]
    finally:
        release.set()
        if not owner_task.done():
            owner_task.cancel()
        if contender is not None and not contender.done():
            contender.cancel()
        await asyncio.gather(owner_task, return_exceptions=True)
        if contender is not None:
            await asyncio.gather(contender, return_exceptions=True)
