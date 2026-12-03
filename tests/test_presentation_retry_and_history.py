"""Retained presentation, retry, presented history, and raw reads (S27 spec 1..17)."""

from collections.abc import Callable
from copy import deepcopy
from pathlib import Path

import pytest
from test_compaction_manual import SID
from test_compaction_restore import Harness
from test_undo_turn import Passthrough

from backend_logic.conversation.contracts import BoundaryError
from backend_logic.presentation.contracts import OutputContext, OutputTexts
from backend_logic.sessions.errors import PresentationUnavailableError, SessionNotFoundError
from backend_logic.sessions.presentation.contracts import (
    MoveSuggestion,
    OpeningSuggestionsPayload,
    SuggestionsPayload,
)
from backend_logic.sessions.presentation.present import run as presenting_output
from backend_logic.sessions.presentation.present.contracts import Input as PresentInput
from backend_logic.sessions.presentation.retry import run as retrying_presentation
from backend_logic.sessions.presentation.retry.contracts import Input as RetryInput
from backend_logic.sessions.reader.history import run as reading_presented_history
from backend_logic.sessions.reader.history.contracts import Input as PresentedHistoryInput
from backend_logic.sessions.reader.read import run as reading_presented_state
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.history_read import run as reading_raw_history
from backend_logic.sessions.state.history_read.contracts import Input as RawHistoryInput
from backend_logic.sessions.state.read import run as reading_raw_state
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind


class UpperFilter:
    def __init__(self) -> None:
        self.contexts: list[OutputContext] = []
        self.keys: list[list[str]] = []

    async def filter(self, initial: OutputTexts, *, context: OutputContext) -> OutputTexts:
        self.contexts.append(context)
        self.keys.append(list(initial.texts))
        return OutputTexts(
            initial.operation,
            initial.viewer_id,
            {key: value.upper() for key, value in initial.texts.items()},
        )


class BadFilter:
    def __init__(self, mode: str) -> None:
        self.mode = mode

    async def filter(self, initial: OutputTexts, *, context: OutputContext) -> OutputTexts:
        if self.mode == "erase":
            target = next(k for k, v in initial.texts.items() if v.strip())
            return OutputTexts(
                initial.operation,
                initial.viewer_id,
                {k: ("" if k == target else v) for k, v in initial.texts.items()},
            )
        if self.mode == "drop_key":
            first = next(iter(initial.texts))
            return OutputTexts(
                initial.operation,
                initial.viewer_id,
                {k: v for k, v in initial.texts.items() if k != first},
            )
        raise RuntimeError("filter boom")


def suggestions_payload() -> SuggestionsPayload:
    return SuggestionsPayload(
        [
            MoveSuggestion("Hi", "", "wave"),
            MoveSuggestion("", "hm", ""),
            MoveSuggestion("Go", "t", "a"),
        ]
    )


def openings_payload() -> OpeningSuggestionsPayload:
    return OpeningSuggestionsPayload(["One; two...", "Three; four...", "Five; six..."])


def next_ids() -> list[str]:
    return [f"{i:032x}" for i in range(1, 20)]


def const_id(value: str) -> Callable[[], str]:
    return lambda: value


async def test_retain_two_operations_replace_and_retry(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = run.seed()
    ids = iter(next_ids())
    payload = suggestions_payload()
    snapshot = deepcopy(payload)

    async with run.locks.session(SID):
        out1 = await presenting_output.run(
            PresentInput(state, "suggestions", payload, retain=True),
            store=run.store,
            output_filter=Passthrough(),
            new_operation_id=lambda: next(ids),
        )
    assert out1 == snapshot and out1 is not payload
    doc = run.store.read_json(f"sessions/{SID}/presentation.json")
    assert isinstance(doc, dict) and doc["schema_version"] == 1
    ops = doc["operations"]
    assert isinstance(ops, dict) and list(ops) == ["suggestions"]
    sug_entry = ops["suggestions"]
    assert isinstance(sug_entry, dict)
    first_id = sug_entry["operation_id"]
    assert isinstance(first_id, str)

    # Case 2: retaining opening-suggestions keeps both in insertion order.
    async with run.locks.session(SID):
        out2 = await presenting_output.run(
            PresentInput(state, "opening-suggestions", openings_payload(), retain=True),
            store=run.store,
            output_filter=Passthrough(),
            new_operation_id=lambda: next(ids),
        )
    assert out2 == openings_payload()
    doc2 = run.store.read_json(f"sessions/{SID}/presentation.json")
    assert isinstance(doc2, dict) and isinstance(doc2["operations"], dict)
    assert list(doc2["operations"]) == ["suggestions", "opening-suggestions"]

    # Case 3: replacing suggestions updates its operation_id without duplicating keys.
    async with run.locks.session(SID):
        await presenting_output.run(
            PresentInput(state, "suggestions", payload, retain=True),
            store=run.store,
            output_filter=Passthrough(),
            new_operation_id=lambda: next(ids),
        )
    doc3 = run.store.read_json(f"sessions/{SID}/presentation.json")
    assert isinstance(doc3, dict) and isinstance(doc3["operations"], dict)
    assert list(doc3["operations"]) == ["suggestions", "opening-suggestions"]
    second_entry = doc3["operations"]["suggestions"]
    assert isinstance(second_entry, dict)
    second_id = second_entry["operation_id"]
    assert isinstance(second_id, str) and second_id != first_id

    # Case 4: retry returns equal payload and does NOT touch presentation.json bytes.
    before_bytes = run.store.path(f"sessions/{SID}/presentation.json").read_bytes()
    retried = await retrying_presentation.run(
        RetryInput(SessionId(SID), "suggestions", second_id),
        store=run.store,
        locks=run.locks,
        output_filter=Passthrough(),
        new_operation_id=lambda: next(ids),
    )
    assert retried == snapshot
    assert run.store.path(f"sessions/{SID}/presentation.json").read_bytes() == before_bytes


async def test_retry_errors_and_superseding(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = run.seed()
    state.characters[ActorId("C2")] = Character(
        Mind("Bruno", "calm", [], "neutral"), Body("Bruno", "plain", "plain")
    )
    state.scene.present_characters = [ActorId("C1"), ActorId("C2"), "Player"]
    run.write(state)

    # Case 5: no file -> missing literal
    with pytest.raises(PresentationUnavailableError, match="No retained presentation"):
        await retrying_presentation.run(
            RetryInput(SessionId(SID), "suggestions", "a" * 32),
            store=run.store,
            locks=run.locks,
            output_filter=Passthrough(),
            new_operation_id=lambda: "x" * 32,
        )

    # Retain suggestions only -> missing opening-suggestions raises missing literal
    op_id = "1" * 32
    async with run.locks.session(SID):
        await presenting_output.run(
            PresentInput(state, "suggestions", suggestions_payload(), retain=True),
            store=run.store,
            output_filter=Passthrough(),
            new_operation_id=lambda: op_id,
        )
    with pytest.raises(PresentationUnavailableError, match="No retained presentation"):
        await retrying_presentation.run(
            RetryInput(SessionId(SID), "opening-suggestions", "b" * 32),
            store=run.store,
            locks=run.locks,
            output_filter=Passthrough(),
            new_operation_id=lambda: "x" * 32,
        )

    # Case 6: wrong operation_id -> superseded
    with pytest.raises(PresentationUnavailableError, match="superseded"):
        await retrying_presentation.run(
            RetryInput(SessionId(SID), "suggestions", "2" * 32),
            store=run.store,
            locks=run.locks,
            output_filter=Passthrough(),
            new_operation_id=lambda: "x" * 32,
        )

    # Case 7: revision change -> superseded
    bumped = run.read()
    bumped.revision += 1
    run.write(bumped)
    with pytest.raises(PresentationUnavailableError, match="superseded"):
        await retrying_presentation.run(
            RetryInput(SessionId(SID), "suggestions", op_id),
            store=run.store,
            locks=run.locks,
            output_filter=Passthrough(),
            new_operation_id=lambda: "x" * 32,
        )

    # Case 8: control change -> superseded even if revision matched
    bumped.control = type(bumped.control)(ActorId("C2"))
    bumped.revision = state.revision
    run.write(bumped)
    with pytest.raises(PresentationUnavailableError, match="superseded"):
        await retrying_presentation.run(
            RetryInput(SessionId(SID), "suggestions", op_id),
            store=run.store,
            locks=run.locks,
            output_filter=Passthrough(),
            new_operation_id=lambda: "x" * 32,
        )

    # Case 9: missing session -> SessionNotFoundError
    with pytest.raises(SessionNotFoundError):
        await retrying_presentation.run(
            RetryInput(SessionId("ghost"), "suggestions", op_id),
            store=run.store,
            locks=run.locks,
            output_filter=Passthrough(),
            new_operation_id=lambda: "x" * 32,
        )


async def test_filters_retain_before_filter_and_bad_schema(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = run.seed()
    upper = UpperFilter()
    op_id = "c" * 32

    # Case 13: non-retained present does not write presentation.json
    assert not run.store.path(f"sessions/{SID}/presentation.json").exists()
    async with run.locks.session(SID):
        non_retained = await presenting_output.run(
            PresentInput(state, "suggestions", suggestions_payload(), retain=False),
            store=run.store,
            output_filter=UpperFilter(),
            new_operation_id=const_id("a" * 32),
        )
    assert isinstance(non_retained, SuggestionsPayload)
    assert not run.store.path(f"sessions/{SID}/presentation.json").exists()

    # Case 10: upper filter transforms returned payload, retained payload stays untransformed
    async with run.locks.session(SID):
        out = await presenting_output.run(
            PresentInput(state, "suggestions", suggestions_payload(), retain=True),
            store=run.store,
            output_filter=upper,
            new_operation_id=lambda: op_id,
        )
    assert out == SuggestionsPayload(
        [
            MoveSuggestion("HI", "", "WAVE"),
            MoveSuggestion("", "HM", ""),
            MoveSuggestion("GO", "T", "A"),
        ]
    )
    assert upper.keys == [
        [
            "suggestions/0/speech",
            "suggestions/0/thought",
            "suggestions/0/action",
            "suggestions/1/speech",
            "suggestions/1/thought",
            "suggestions/1/action",
            "suggestions/2/speech",
            "suggestions/2/thought",
            "suggestions/2/action",
        ]
    ]
    doc = run.store.read_json(f"sessions/{SID}/presentation.json")
    assert isinstance(doc, dict) and isinstance(doc["operations"], dict)
    retained = doc["operations"]["suggestions"]
    assert isinstance(retained, dict)
    assert retained["payload"] == {
        "suggestions": [
            {"speech": "Hi", "thought": "", "action": "wave"},
            {"speech": "", "thought": "hm", "action": ""},
            {"speech": "Go", "thought": "t", "action": "a"},
        ]
    }

    # Cases 11, 12, 17: erase / drop_key / raise -> BoundaryError with operation_id, file written
    for mode in ("erase", "drop_key", "raise"):
        fail_id = "d" * 32
        with pytest.raises(BoundaryError) as caught:
            async with run.locks.session(SID):
                await presenting_output.run(
                    PresentInput(state, "suggestions", suggestions_payload(), retain=True),
                    store=run.store,
                    output_filter=BadFilter(mode),
                    new_operation_id=const_id(fail_id),
                )
        err = caught.value
        assert (err.phase, err.operation, err.operation_id, err.committed) == (
            "output",
            "suggestions",
            fail_id,
            False,
        )
        doc_after = run.store.read_json(f"sessions/{SID}/presentation.json")
        assert isinstance(doc_after, dict) and isinstance(doc_after["operations"], dict)
        entry = doc_after["operations"]["suggestions"]
        assert isinstance(entry, dict) and entry["operation_id"] == fail_id

    # Case 16: schema_version 2 -> BoundaryError with operation_id=None, file unchanged
    run.store.write_json(
        f"sessions/{SID}/presentation.json", {"schema_version": 2, "operations": {}}
    )
    bad_bytes = run.store.path(f"sessions/{SID}/presentation.json").read_bytes()
    with pytest.raises(BoundaryError) as caught16:
        async with run.locks.session(SID):
            await presenting_output.run(
                PresentInput(state, "suggestions", suggestions_payload(), retain=True),
                store=run.store,
                output_filter=upper,
                new_operation_id=lambda: "e" * 32,
            )
    err16 = caught16.value
    assert (err16.phase, err16.operation, err16.operation_id, err16.committed) == (
        "output",
        "suggestions",
        None,
        False,
    )
    assert run.store.path(f"sessions/{SID}/presentation.json").read_bytes() == bad_bytes


async def test_presented_history_limit_and_raw_missing_reads(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    run.seed()
    upper = UpperFilter()

    # Case 14: limit 3 matches tail of presented state; limit 0 returns all 10 rows
    state_view = await reading_presented_state.run(
        SessionId(SID),
        store=run.store,
        locks=run.locks,
        output_filter=Passthrough(),
        new_operation_id=lambda: "f" * 32,
    )
    tail3 = await reading_presented_history.run(
        PresentedHistoryInput(SessionId(SID), limit=3),
        store=run.store,
        locks=run.locks,
        output_filter=Passthrough(),
        new_operation_id=lambda: "f" * 32,
    )
    assert len(tail3) == 3 and tail3 == state_view.history[-3:]

    all_rows = await reading_presented_history.run(
        PresentedHistoryInput(SessionId(SID), limit=0),
        store=run.store,
        locks=run.locks,
        output_filter=upper,
        new_operation_id=lambda: "f" * 32,
    )
    assert len(all_rows) == 10
    assert [row.content for row in all_rows] == [row.content.upper() for row in state_view.history]
    assert upper.keys[-1] == [f"{index}/content" for index in range(10)]

    with pytest.raises(BoundaryError) as caught_hist:
        await reading_presented_history.run(
            PresentedHistoryInput(SessionId(SID), limit=3),
            store=run.store,
            locks=run.locks,
            output_filter=BadFilter("erase"),
            new_operation_id=lambda: "f" * 32,
        )
    assert (caught_hist.value.operation, caught_hist.value.operation_id) == ("history", None)

    # Case 15: raw get_history / get_state on missing session return [] / None
    assert (
        await reading_raw_history.run(
            RawHistoryInput(SessionId("ghost")), store=run.store, locks=run.locks
        )
        == []
    )
    assert (
        await reading_raw_state.run(SessionId("ghost"), store=run.store, locks=run.locks)
    ).state is None
