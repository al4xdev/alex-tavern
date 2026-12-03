from copy import deepcopy

import pytest
from session_state_fakes import case

from backend_logic.llm.request.contracts import Message
from backend_logic.llm.request.messages.encode.run import run as encode_messages
from backend_logic.roles.character.context.history.contracts import (
    HistoryText,
    Input,
    ProjectedRow,
    VisibleRow,
)
from backend_logic.roles.character.context.history.pipeline import Pipe
from backend_logic.roles.character.context.history.run import run
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.perspective import PersonView


def fixture(window: int | None, known: bool) -> Input:
    state = case("synthetic-history", 2, "undo-secret").state
    viewer, other = ActorId("C1"), ActorId("C2")
    state.history.inputs[0].records = [
        HistoryRecord(viewer, "I distrust C2.", "thought", False, None, "whisper"),
        HistoryRecord(other, "OTHER-THOUGHT", "thought", False, [viewer], "whisper"),
        HistoryRecord(other, "HIDDEN-SECRET", "speech", False, [], "whisper"),
        HistoryRecord("Narrator", "OMNISCIENT", "narration", False, None, "zone"),
        HistoryRecord(other, "Bruno gave C1 KEY-42.", "speech", False, [viewer], "whisper"),
        HistoryRecord(viewer, "Reach toward C2.", "action", False, [], "zone"),
    ]
    return Input(
        state.history,
        viewer,
        {viewer: "Ada", other: "Bruno"},
        {other: PersonView(None, "the traveler", 1)} if known else {},
        TokenCount(window) if window is not None else None,
        TokenCount(8),
    )


def expected_rows(known: bool) -> list[ProjectedRow]:
    label = "the traveler" if known else "an unfamiliar person"
    return [
        ProjectedRow(1, "Ada", f"I distrust {label}.", "thought", False),
        ProjectedRow(1, label, f"{label} gave Ada KEY-42.", "speech", True),
        ProjectedRow(1, "Ada", f"Reach toward {label}.", "action", False),
    ]


def expected_text(window: int | None, known: bool) -> str:
    label = "the traveler" if known else "an unfamiliar person"
    thought = f"Turn 1 | TYPE=PRIVATE THOUGHT | SPEAKER=Ada: I distrust {label}."
    speech = (
        "Turn 1 | TYPE=WHISPERED SPEECH (confidential, not everyone present perceived this)"
        f" | SPEAKER={label}: {label} gave Ada KEY-42."
    )
    action = f"Turn 1 | TYPE=ACTION | SPEAKER=Ada: Reach toward {label}."
    return "\n".join(
        [thought, speech, action]
        if window is None
        else [speech]
        if window == 10
        else [speech, action]
    )


def finite_leaves(monkeypatch: pytest.MonkeyPatch, known: bool) -> None:
    # Six finite cases, not a generic alternate implementation. Identity and wire codecs real.
    def prepare(pipe: Pipe) -> Pipe:
        initial = pipe.container.input
        assert initial is not None
        assert initial.viewer_id == "C1" and initial.output_tokens == 8
        assert initial.people is not None
        pipe.container.names = dict(initial.canonical_names)
        pipe.container.people = {
            ActorId("C2"): deepcopy(
                initial.people.get(ActorId("C2"), PersonView(None, "an unfamiliar person", 0))
            )
        }
        pipe.container.ledgered = True
        return pipe

    def visible(pipe: Pipe) -> Pipe:
        initial = pipe.container.input
        assert initial is not None and pipe.container.names is not None
        records = initial.history.inputs[0].records
        assert len(records) == 6 and records[1].content_type == "thought"
        first, spoken, attempted = records[0], records[4], records[5]
        pipe.container.visible = [
            VisibleRow(1, first.speaker, first.content, "thought", False),
            VisibleRow(1, spoken.speaker, spoken.content, "speech", True),
            VisibleRow(1, attempted.speaker, attempted.content, "action", False),
        ]
        return pipe

    def select(pipe: Pipe) -> Pipe:
        initial, rows = pipe.container.input, pipe.container.projected
        assert initial is not None and rows == expected_rows(known)
        assert rows is not None
        pipe.container.selected = (
            rows
            if initial.context_max is None
            else rows[1:2]
            if initial.context_max == 10
            else rows[1:]
        )
        return pipe

    def render(pipe: Pipe) -> Pipe:
        initial, rows = pipe.container.input, pipe.container.selected
        assert initial is not None and rows is not None
        expected = expected_rows(known)
        selected = (
            expected
            if initial.context_max is None
            else expected[1:2]
            if initial.context_max == 10
            else expected[1:]
        )
        assert rows == selected
        pipe.container.text = HistoryText(expected_text(initial.context_max, known))
        return pipe

    monkeypatch.setattr(Pipe, "prepare_view", prepare)
    monkeypatch.setattr(Pipe, "select_visible", visible)
    monkeypatch.setattr(Pipe, "select_window", select)
    monkeypatch.setattr(Pipe, "render", render)


@pytest.mark.parametrize("finite", [True, False])
@pytest.mark.parametrize("window", [None, 10, 20])
@pytest.mark.parametrize("known", [True, False])
def test_history_crosses_actual_identity_and_message_wire_without_private_rows(
    monkeypatch: pytest.MonkeyPatch, finite: bool, window: int | None, known: bool
) -> None:
    if finite:
        finite_leaves(monkeypatch, known)
    initial = fixture(window, known)
    before = deepcopy(initial)
    text = run(initial)
    assert text == expected_text(window, known)
    assert encode_messages((Message("user", text),)) == ({"role": "user", "content": text},)
    assert initial == before
    assert all(
        secret not in text
        for secret in (
            "C1",
            "C2",
            "Bruno",
            "OTHER-THOUGHT",
            "HIDDEN-SECRET",
            "OMNISCIENT",
            "undo-secret",
        )
    )
    # Private historical snapshots and undo metadata do not decide prompt retention.
    initial.history.inputs[0].before.plugins.by_plugin["fixture"] = {
        "note": "different-private-undo"
    }
    assert run(initial) == text
