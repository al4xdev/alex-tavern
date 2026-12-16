"""D-only code-guided diagnostics, NOT new Source differential fixtures.

Branches such as "Narrator" speaker, empty history "  (none, first turn)",
local fallback "  (none within the history window)", and multi-recipient
audiences are code-guided diagnostics and were not exercised in the sealed
Source S12 execution. These tests make no reachability claim.
"""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest
from local_capture_fakes import local_state

from backend_logic.roles.director.local.capture.contracts import CapturedHistoryRow, CapturedRecord
from backend_logic.roles.director.prompts.user.history.contracts import HistoryEntry, Input
from backend_logic.roles.director.prompts.user.history.pipeline import Pipe
from backend_logic.roles.director.prompts.user.history.run import run
from backend_logic.roles.director.prompts.user.prefix.contracts import Input as PrefixInput
from backend_logic.roles.director.prompts.user.prefix.contracts import UserPrefix
from backend_logic.roles.director.prompts.user.prefix.run import run as render_prefix
from backend_logic.roles.director.prompts.user.prepare.contracts import (
    GlobalHistory,
    LocalHistory,
    PreparedHistory,
)
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.roles.director.references.capture.run import run as capture
from backend_logic.sessions.state.history import HistoryRecord, InputHistory, InputRecord
from backend_logic.world.characters.contracts import ActorId


def fixture(
    *,
    local: bool = True,
    empty_history: bool = False,
    event_lines: tuple[str, ...] = (
        "  Turn 4 | LOCAL observation | Witnesses: Synthetic Ada | ok",
    ),
) -> Input:
    state = local_state("no-front")
    references = capture(ReferenceInput(state.characters, state.scene))
    prefix = render_prefix(PrefixInput(state.characters, state.scene, references, None, ""))
    anchor = deepcopy(state.history.inputs[0].before)
    history: PreparedHistory
    if local:
        rows = (
            []
            if empty_history
            else [
                CapturedHistoryRow(
                    4,
                    anchor,
                    None,
                    CapturedRecord(ActorId("C1"), "local speech", "speech", False, None, "zone"),
                ),
                CapturedHistoryRow(
                    5,
                    anchor,
                    None,
                    CapturedRecord(
                        ActorId("C2"),
                        "local whisper",
                        "action",
                        False,
                        (ActorId("C1"),),
                        "whisper",
                    ),
                ),
            ]
        )
        history = LocalHistory(rows)
    else:
        inputs = (
            []
            if empty_history
            else [
                InputRecord(
                    4,
                    anchor,
                    None,
                    [
                        HistoryRecord(
                            ActorId("C1"), "global speech", "speech", False, None, "zone"
                        ),
                        HistoryRecord(
                            "Narrator", "environmental beat", "narration", False, None, "zone"
                        ),
                    ],
                )
            ]
        )
        history = GlobalHistory(InputHistory(3, inputs))
    return Input(prefix, references, history, event_lines)


def test_global_history_flattens_inputs_and_omits_events_while_keeping_list_identity() -> None:
    state = local_state("no-front")
    references = capture(ReferenceInput(state.characters, state.scene))
    prefix = render_prefix(PrefixInput(state.characters, state.scene, references, None, ""))
    prefix_before = list(prefix.lines)
    anchor = deepcopy(state.history.inputs[0].before)
    audience_list = [ActorId("C2"), ActorId("C1"), ActorId("C2")]
    thought_audience = [ActorId("C1")]
    records_four = [
        HistoryRecord("Narrator", "cold wind", "narration", False, [ActorId("C1")], "zone"),
        HistoryRecord(
            ActorId("C2"), "secret thought", "thought", False, thought_audience, "whisper"
        ),
    ]
    records_five = [
        HistoryRecord(ActorId("C1"), "multi whisper", "speech", False, audience_list, "whisper"),
        HistoryRecord(ActorId("C2"), "empty whisper", "action", False, [], "whisper"),
    ]
    history = GlobalHistory(
        InputHistory(
            3,
            [
                InputRecord(4, anchor, None, records_four),
                InputRecord(5, anchor, None, records_five),
            ],
        )
    )
    initial = Input(
        prefix,
        references,
        history,
        ("  Turn 4 | LOCAL observation | Witnesses: Synthetic Ada | ignored in global",),
    )
    pipe = Pipe.get(initial).copy_history()
    assert pipe.container.lines is prefix.lines
    assert pipe.container.entries == (
        HistoryEntry(4, "Narrator", "narration", "cold wind", (ActorId("C1"),)),
        HistoryEntry(4, ActorId("C2"), "thought", "secret thought", (ActorId("C1"),)),
        HistoryEntry(
            5,
            ActorId("C1"),
            "speech",
            "multi whisper",
            (ActorId("C2"), ActorId("C1"), ActorId("C2")),
        ),
        HistoryEntry(5, ActorId("C2"), "action", "empty whisper", ()),
    )
    # Mutating source lists after copy_history does not alter snapshotted entries.
    audience_list.append(ActorId("C1"))
    result = pipe.render_history().render_events().materialize()
    assert result.lines is prefix.lines
    assert result.lines[: len(prefix_before)] == prefix_before
    assert result.lines[len(prefix_before) :] == [
        "HISTORY:",
        "  Turn 4 | TYPE=narration [WHISPERED, perceived only by: Synthetic Ada]"
        " | SPEAKER=Narrator: cold wind",
        "  Turn 4 | TYPE=PRIVATE THOUGHT (only you perceive this; no character does)"
        " | SPEAKER=Synthetic Bo: secret thought",
        "  Turn 5 | TYPE=speech"
        " [WHISPERED, perceived only by: Synthetic Bo, Synthetic Ada, Synthetic Bo]"
        " | SPEAKER=Synthetic Ada: multi whisper",
        "  Turn 5 | TYPE=action [WHISPERED, perceived only by: ]"
        " | SPEAKER=Synthetic Bo: empty whisper",
        "",
    ]
    assert "ACCEPTED FRONT EVENTS" not in "\n".join(result.lines)
    assert thought_audience == [ActorId("C1")]


@pytest.mark.parametrize("local", (False, True))
def test_empty_history_and_local_events_fallback(local: bool) -> None:
    initial = fixture(local=local, empty_history=True, event_lines=())
    prefix_before = list(initial.prefix.lines)
    result = run(initial)
    assert result.lines is initial.prefix.lines
    expected_tail = ["HISTORY:", "  (none, first turn)", ""]
    if local:
        expected_tail += [
            "ACCEPTED FRONT EVENTS (confirmed occurrences, not raw global narration):",
            "  (none within the history window)",
            "",
        ]
    assert result.lines == [*prefix_before, *expected_tail]


def test_local_history_renders_provided_event_lines_and_preserves_prefix() -> None:
    events = (
        "  Turn 4 | LOCAL observation | Witnesses: Synthetic Ada | first event",
        "  Turn 4 | RECEIVED observation | Witnesses: Synthetic Bo | second event",
    )
    initial = fixture(local=True, empty_history=False, event_lines=events)
    assert isinstance(initial.history, LocalHistory)
    rows_before = list(initial.history.rows)
    prefix_before = list(initial.prefix.lines)
    result = run(initial)
    assert result.lines is initial.prefix.lines
    assert initial.history.rows == rows_before
    assert result.lines == [
        *prefix_before,
        "HISTORY:",
        "  Turn 4 | TYPE=speech | SPEAKER=Synthetic Ada: local speech",
        "  Turn 5 | TYPE=action [WHISPERED, perceived only by: Synthetic Ada]"
        " | SPEAKER=Synthetic Bo: local whisper",
        "",
        "ACCEPTED FRONT EVENTS (confirmed occurrences, not raw global narration):",
        *events,
        "",
    ]


def test_public_lookups_occur_only_in_render_history_in_exact_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = local_state("no-front")
    references = capture(ReferenceInput(state.characters, state.scene))
    prefix = UserPrefix(["CHARACTERS PRESENT:", ""])
    anchor = deepcopy(state.history.inputs[0].before)
    history = GlobalHistory(
        InputHistory(
            3,
            [
                InputRecord(
                    4,
                    anchor,
                    None,
                    [
                        HistoryRecord("Narrator", "bell rings", "narration", False, None, "zone"),
                        HistoryRecord(
                            ActorId("C2"),
                            "hidden thought",
                            "thought",
                            False,
                            [ActorId("C1")],
                            "whisper",
                        ),
                        HistoryRecord(
                            ActorId("C1"),
                            "whispered plan",
                            "speech",
                            False,
                            [ActorId("C2"), ActorId("C1")],
                            "whisper",
                        ),
                    ],
                )
            ],
        )
    )
    initial = Input(prefix, references, history, ())
    calls: list[tuple[References, str]] = []
    real_public = References.public

    def public(receiver: References, identity: str) -> str:
        calls.append((receiver, identity))
        return real_public(receiver, identity)

    monkeypatch.setattr(References, "public", public)
    pipe = Pipe.get(initial).copy_history()
    assert calls == []
    pipe.render_history()
    assert calls == [
        (references, ActorId("C2")),
        (references, ActorId("C1")),
        (references, ActorId("C2")),
        (references, ActorId("C1")),
    ]
    pipe.render_events()
    assert len(calls) == 4
    result = pipe.materialize()
    assert result.lines is prefix.lines


@pytest.mark.parametrize("stage", ("empty", "copied", "history", "events"))
def test_exact_stage_guards(
    stage: Literal["empty", "copied", "history", "events"],
) -> None:
    pipe = Pipe.get(fixture())
    pipe.container.stage = stage
    for method in (pipe.render_history, pipe.render_events, pipe.materialize):
        with pytest.raises(RuntimeError):
            method()
    if stage != "empty":
        with pytest.raises(RuntimeError):
            pipe.copy_history()
    missing = Pipe()
    with pytest.raises(RuntimeError):
        missing.copy_history()


@pytest.mark.parametrize("missing", ("input", "lines", "entries", "detached_lines"))
@pytest.mark.parametrize("stage", ("copied", "history"))
def test_required_intermediates_and_list_identity_guard(
    missing: Literal["input", "lines", "entries", "detached_lines"],
    stage: Literal["copied", "history"],
) -> None:
    pipe = Pipe.get(fixture()).copy_history()
    if stage == "history":
        pipe.render_history()
    if missing == "input":
        pipe.container.input = None
    elif missing == "lines":
        pipe.container.lines = None
    elif missing == "entries":
        pipe.container.entries = None
    else:
        assert pipe.container.lines is not None
        pipe.container.lines = list(pipe.container.lines)
    with pytest.raises(RuntimeError):
        if stage == "copied":
            pipe.render_history()
        else:
            pipe.render_events()
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_unknown_reference_fails_without_completing() -> None:
    initial = replace(fixture(local=True), references=References((), ()))
    pipe = Pipe.get(initial).copy_history()
    with pytest.raises(ValueError, match="Unknown canonical actor reference"):
        pipe.render_history()
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_each_completed_stage_rejects_repeat_and_partial_materialization() -> None:
    pipe = Pipe.get(fixture())
    for method in (pipe.copy_history, pipe.render_history, pipe.render_events):
        with pytest.raises(RuntimeError):
            pipe.materialize()
        method()
        with pytest.raises(RuntimeError):
            method()
    assert pipe.materialize().lines is pipe.container.lines
