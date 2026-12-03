"""Actual Character-history composition, including explicit corrections to source selection."""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest
from session_state_fakes import case

from backend_logic.llm.request.contracts import Message
from backend_logic.llm.request.messages.encode.run import run as encode_messages
from backend_logic.roles.character.context.history.contracts import Input, ProjectedRow, VisibleRow
from backend_logic.roles.character.context.history.pipeline import Pipe
from backend_logic.roles.character.context.history.run import run
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import ControlOwnership
from backend_logic.sessions.state.history import (
    AudienceOrigin,
    ContentType,
    HistoryRecord,
    InputHistory,
    InputRecord,
)
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.characters.perspective import PersonView, Perspective

A, B = ActorId("C1"), ActorId("C2")


def fixture(records: list[HistoryRecord], window: int | None, output: int) -> Input:
    state = case("character-history", 1, "PRIVATE-UNDO-777").state
    state.history.inputs[0].records = records
    return Input(
        state.history,
        A,
        {A: "Ada", B: "Bruno"},
        {B: PersonView(None, "the traveler", 1)},
        TokenCount(window) if window is not None else None,
        TokenCount(output),
    )


def spoken(texts: list[str]) -> list[HistoryRecord]:
    return [HistoryRecord(A, text, "speech", False, None, "zone") for text in texts]


def project(initial: Input) -> Pipe:
    return Pipe.get(initial).prepare_view().select_visible().project_identities()


@pytest.mark.parametrize("kind", ["speech", "action", "thought"])
@pytest.mark.parametrize("origin", ["whisper", "zone", "cluster"])
def test_author_public_and_restricted_visibility_with_private_thought_precedence(
    kind: Literal["speech", "action", "thought"], origin: AudienceOrigin
) -> None:
    rows = [
        HistoryRecord(A, "own", kind, False, [], origin),
        HistoryRecord(B, "public", kind, False, None, origin),
        HistoryRecord(B, "shared", kind, False, [A], origin),
        HistoryRecord(B, "hidden", kind, False, [], origin),
        HistoryRecord("Narrator", "OMNISCIENT-444", "narration", False, [A], origin),
    ]
    initial = fixture(rows, None, 8)
    before = deepcopy(initial)
    pipe = project(initial)
    confidential = origin == "whisper" and kind != "thought"
    assert pipe.container.projected == (
        [ProjectedRow(1, "Ada", "own", "thought", False)]
        if kind == "thought"
        else [
            ProjectedRow(1, "Ada", "own", kind, confidential),
            ProjectedRow(1, "the traveler", "public", kind, False),
            ProjectedRow(1, "the traveler", "shared", kind, confidential),
        ]
    )
    text = pipe.select_window().render().materialize()
    assert "hidden" not in text and "OMNISCIENT" not in text
    if kind == "thought":
        assert text == "Turn 1 | TYPE=PRIVATE THOUGHT | SPEAKER=Ada: own"
    elif origin == "whisper":
        assert text == (
            f"Turn 1 | TYPE=WHISPERED {kind.upper()} "
            "(confidential, not everyone present perceived this) | SPEAKER=Ada: own\n"
            f"Turn 1 | TYPE={kind.upper()} | SPEAKER=the traveler: public\n"
            f"Turn 1 | TYPE=WHISPERED {kind.upper()} "
            "(confidential, not everyone present perceived this) | SPEAKER=the traveler: shared"
        )
    else:
        assert text == (
            f"Turn 1 | TYPE={kind.upper()} | SPEAKER=Ada: own\n"
            f"Turn 1 | TYPE={kind.upper()} | SPEAKER=the traveler: public\n"
            f"Turn 1 | TYPE={kind.upper()} | SPEAKER=the traveler: shared"
        )
    assert encode_messages((Message("user", text),)) == ({"role": "user", "content": text},)
    assert initial == before


@pytest.mark.parametrize("kind", ["speech", "action", "thought", "narration"])
def test_invisible_unknown_authors_do_not_enter_identity_or_window(kind: ContentType) -> None:
    initial = fixture(
        [
            HistoryRecord(
                ActorId("UNKNOWN99"),
                "C2 PRIVATE-CODE-99",
                kind,
                False,
                [A] if kind in ("thought", "narration") else [],
                "whisper",
            ),
            *spoken(["visible"]),
        ],
        1,
        1,
    )
    assert run(initial) == "(none)"
    assert project(initial).container.visible == [VisibleRow(1, A, "visible", "speech", False)]


@pytest.mark.parametrize("kind", ["speech", "action"])
@pytest.mark.parametrize("public", [True, False])
def test_visible_unknown_author_fails_closed_before_trimming(
    kind: Literal["speech", "action"], public: bool
) -> None:
    initial = fixture(
        [
            HistoryRecord(
                ActorId("UNKNOWN99"), "old", kind, False, None if public else [A], "zone"
            ),
            *spoken(["new"]),
        ],
        1,
        1,
    )
    before = deepcopy(initial)
    with pytest.raises(ValueError):
        run(initial)
    assert initial == before


def test_historical_actor_owns_thought_independently_of_current_control_and_undo() -> None:
    state = case("stable-author", 1, "private").state
    state.characters[B] = Character(
        Mind("Bruno", "secret", [], "calm"), Body("Bruno", "body", "coat")
    )
    state.scene.present_characters = [A, B, "Player"]
    state.history.inputs[0].records = [
        HistoryRecord(A, "my previous thought", "thought", False, None, "zone"),
        HistoryRecord(B, "other thought", "thought", False, [A], "whisper"),
    ]
    initial = Input(state.history, A, {A: "Ada", B: "Bruno"}, {}, None, TokenCount(8))
    text = run(initial)
    state.control = ControlOwnership(B)
    anchor = state.history.inputs[0].before
    anchor.scene.physical_facts["SECRET"] = "UNKNOWN-CODE-777"
    anchor.scene.present_characters = [B, "Player"]
    anchor.bodies[A].physical_description = "CHANGED-PRIVATE-BODY"
    anchor.moods[A] = "PRIVATE-MOOD"
    anchor.plugins.by_plugin["fixture"] = {"note": "DIFFERENT-UNDO"}
    anchor.perspectives[B] = Perspective(0, 0, {}, ["PRIVATE-MEMORY"], "SECRET-SUMMARY", 0)
    assert (
        run(initial) == text == "Turn 1 | TYPE=PRIVATE THOUGHT | SPEAKER=Ada: my previous thought"
    )
    assert not hasattr(initial, "control") and not hasattr(initial, "scene")


@pytest.mark.parametrize("known", [False, True])
def test_unknown_or_believed_alias_replaces_both_label_and_canonical_content(known: bool) -> None:
    initial = fixture([HistoryRecord(B, "Bruno told C1.", "speech", False, None, "zone")], None, 8)
    initial = replace(initial, people={B: PersonView("a friend", "guest", 3)} if known else {})
    label = "a friend" if known else "an unfamiliar person"
    assert run(initial) == f"Turn 1 | TYPE=SPEECH | SPEAKER={label}: {label} told Ada."


def test_literal_escaped_names_and_aliases_cross_real_identity_and_wire() -> None:
    initial = fixture(
        [HistoryRecord(B, "Dr. Lúa+ arrived; DrX Lúa+ stayed. C1!", "speech", False, None, "zone")],
        None,
        8,
    )
    initial = replace(
        initial,
        canonical_names={A: "Ada", B: "Dr. Lúa+"},
        people={B: PersonView(r"Mx. \1", "guest", 1)},
    )
    expected = r"Turn 1 | TYPE=SPEECH | SPEAKER=Mx. \1: Mx. \1 arrived; DrX Lúa+ stayed. Ada!"
    text = run(initial)
    assert text == expected
    assert encode_messages((Message("user", text),)) == ({"role": "user", "content": expected},)


def test_malformed_alias_and_own_name_reintroducing_spent_id_fail_closed() -> None:
    initial = fixture([HistoryRecord(B, "C2", "speech", False, None, "zone")], None, 8)
    # The real identity pipeline visits C2 before C1; the malformed self name
    # reintroduces C2 after its uncovered-ID pass. This is not a regex mock.
    initial = replace(
        initial, canonical_names={B: "Bruno", A: "C2"}, people={B: PersonView(None, "C1", 1)}
    )
    before = deepcopy(initial)
    with pytest.raises(ValueError, match="declared actor ID"):
        run(initial)
    assert initial == before


def test_capture_detaches_identities_and_selected_rows_without_mutating_caller() -> None:
    initial = fixture([HistoryRecord(B, "C2 spoke.", "speech", False, [A], "whisper")], None, 8)
    assert initial.people is not None
    caller_people = initial.people
    caller_people[A] = PersonView("SELF-POISON", "self", 1)
    caller_people[ActorId("unregistered")] = PersonView("UNKNOWN-POISON", "other", 1)
    before = deepcopy(initial)
    pipe = Pipe.get(initial).prepare_view()
    assert initial == before
    assert pipe.container.names == {A: "Ada", B: "Bruno"}
    assert pipe.container.people == {B: PersonView(None, "the traveler", 1)}
    assert pipe.container.people[B] is not caller_people[B]
    caller_people[B].reference = "CALLER-MUTATION"
    initial.canonical_names[B] = "CHANGED-CANON"
    pipe.select_visible()
    initial.history.inputs[0].records[0].content = "CHANGED-ROW"
    audience = initial.history.inputs[0].records[0].audience
    assert audience is not None
    audience.clear()
    text = pipe.project_identities().select_window().render().materialize()
    assert text == (
        "Turn 1 | TYPE=WHISPERED SPEECH (confidential, not everyone present perceived this)"
        " | SPEAKER=the traveler: the traveler spoke."
    )
    assert pipe.materialize() == text


def test_groups_preserve_turn_number_and_row_order_after_compacted_prefix() -> None:
    initial = fixture([], None, 8)
    anchor = initial.history.inputs[0].before
    history = InputHistory(
        16,
        [
            InputRecord(17, anchor, None, spoken(["first", "second"])),
            InputRecord(18, deepcopy(anchor), None, []),
            InputRecord(19, deepcopy(anchor), None, spoken(["last"])),
        ],
    )
    assert run(replace(initial, history=history)) == (
        "Turn 17 | TYPE=SPEECH | SPEAKER=Ada: first\n"
        "Turn 17 | TYPE=SPEECH | SPEAKER=Ada: second\n"
        "Turn 19 | TYPE=SPEECH | SPEAKER=Ada: last"
    )


def test_source_window_uses_seventy_percent_and_stops_at_first_overflow() -> None:
    initial = fixture(spoken(["cheap", "x" * 80, "z" * 160]), 100, 20)
    pipe = project(initial).select_window()
    assert pipe.container.selected == [ProjectedRow(1, "Ada", "z" * 160, "speech", False)]
    assert pipe.render().materialize() == "Turn 1 | TYPE=SPEECH | SPEAKER=Ada: " + "z" * 160


def test_cost_floors_each_record_before_summing() -> None:
    initial = fixture(spoken(["old", "aaa", "bbb", "cccc"]), 10, 6)
    # Budget one: 0+0+0+1 fits. Summing thirteen characters then flooring would not.
    pipe = project(initial).select_window()
    assert pipe.container.selected == [
        ProjectedRow(1, "Ada", text, "speech", False) for text in ("old", "aaa", "bbb", "cccc")
    ]


@pytest.mark.parametrize("window", [None, 3])
def test_unbounded_or_oversized_newest_preserves_full_text_and_punctuation(
    window: int | None,
) -> None:
    text = "  " + "é" * 5000 + " — line\nnext – line  "
    initial = fixture(spoken([text]), window, 1)
    result = run(initial)
    assert result == "Turn 1 | TYPE=SPEECH | SPEAKER=Ada: " + text
    assert encode_messages((Message("user", result),)) == ({"role": "user", "content": result},)


@pytest.mark.parametrize("output", [7, 8])
def test_nonpositive_budget_keeps_pins_but_no_suffix_or_thought_pins(output: int) -> None:
    initial = fixture(
        [
            *spoken(["CODE-7"]),
            HistoryRecord(A, "THOUGHT-99", "thought", False, None, "zone"),
            *spoken(["latest"]),
        ],
        10,
        output,
    )
    assert run(initial) == "Turn 1 | TYPE=SPEECH | SPEAKER=Ada: CODE-7"


def test_thirteen_equal_rows_pin_only_last_twelve_positions_without_deduplication() -> None:
    initial = fixture(spoken(["CODE-7"] * 13), 1, 1)
    assert initial.history.inputs[0].records[0] == initial.history.inputs[0].records[-1]
    assert initial.history.inputs[0].records[0] is not initial.history.inputs[0].records[-1]
    assert run(initial) == "\n".join(["Turn 1 | TYPE=SPEECH | SPEAKER=Ada: CODE-7"] * 12)


def test_pin_suffix_overlap_appears_once_in_original_chronological_order() -> None:
    initial = fixture(spoken(["OLD-1", "x" * 100, "NEW-2", "end"]), 20, 8)
    pipe = project(initial).select_window()
    assert pipe.container.selected == [
        ProjectedRow(1, "Ada", text, "speech", False) for text in ("OLD-1", "NEW-2", "end")
    ]


@pytest.mark.parametrize("known", [False, True])
def test_unearned_code_shaped_name_and_id_cannot_pin_before_identity_projection(
    known: bool,
) -> None:
    hidden = ActorId("CC77")
    initial = fixture(spoken(["CC77", "ORCHID-741", "KEY-9"]), 1, 1)
    initial = replace(
        initial,
        canonical_names={A: "Ada", hidden: "ORCHID-741"},
        people={hidden: PersonView("ORCHID-741", "guest", 1)} if known else {},
    )
    expected = ["ORCHID-741", "ORCHID-741", "KEY-9"] if known else ["KEY-9"]
    assert run(initial) == "\n".join(
        "Turn 1 | TYPE=SPEECH | SPEAKER=Ada: " + text for text in expected
    )


def test_budget_cost_uses_expanded_projected_reference_not_short_raw_id() -> None:
    initial = fixture(spoken(["C2", "z"]), 10, 6)
    assert run(initial) == "Turn 1 | TYPE=SPEECH | SPEAKER=Ada: z"


def test_budget_cost_uses_short_alias_not_long_raw_canonical_name() -> None:
    canonical = "BrunoWithAnExtremelyLongCanonicalName"
    initial = fixture(spoken([canonical, "z"]), 10, 6)
    initial = replace(
        initial, canonical_names={A: "Ada", B: canonical}, people={B: PersonView("K", "guest", 1)}
    )
    assert run(initial) == (
        "Turn 1 | TYPE=SPEECH | SPEAKER=Ada: K\nTurn 1 | TYPE=SPEECH | SPEAKER=Ada: z"
    )


@pytest.mark.parametrize("window", [None, 1, 100])
def test_empty_or_only_invisible_history_renders_none(window: int | None) -> None:
    initial = fixture([], window, 8)
    assert run(initial) == "(none)"
    initial.history.inputs[0].records = [
        HistoryRecord(B, "secret", "thought", False, [A], "whisper")
    ]
    assert run(initial) == "(none)"
    initial.history.inputs.clear()
    initial.history.compacted_through = 7
    assert run(initial) == "(none)"


@pytest.mark.parametrize("bad", [True, False, 0, -1])
@pytest.mark.parametrize("field", ["context", "output"])
def test_invalid_budget_metadata_fails_before_any_prepared_view(
    bad: int, field: Literal["context", "output"]
) -> None:
    initial = fixture([], None, 8)
    initial = (
        replace(initial, context_max=TokenCount(bad))
        if field == "context"
        else replace(initial, output_tokens=TokenCount(bad))
    )
    pipe = Pipe.get(initial)
    with pytest.raises(ValueError):
        pipe.prepare_view()
    assert pipe.container.names is None and pipe.container.people is None


@pytest.mark.parametrize("viewer", ["Player", "Narrator", "unregistered"])
def test_invalid_viewer_metadata_cannot_initialize_view(viewer: str) -> None:
    initial = replace(fixture([], None, 8), viewer_id=ActorId(viewer))
    with pytest.raises(ValueError):
        run(initial)


@pytest.mark.parametrize("failure", ["negative-prefix", "gap", "player-author"])
def test_invalid_timeline_or_control_marker_fails_even_without_visible_output(
    failure: Literal["negative-prefix", "gap", "player-author"],
) -> None:
    initial = fixture([], None, 8)
    if failure == "negative-prefix":
        initial.history.compacted_through = -1
    elif failure == "gap":
        initial.history.inputs[0].turn_number = 2
    else:
        initial.history.inputs[0].records = [
            HistoryRecord(ActorId("Player"), "hidden", "thought", False, [], "zone")
        ]
    with pytest.raises(ValueError):
        run(initial)


def test_valid_midpipeline_guards_require_each_real_stage_before_materialization() -> None:
    initial = fixture(spoken(["visible"]), None, 8)
    with pytest.raises(RuntimeError):
        Pipe().prepare_view()
    pipe = Pipe.get(initial)
    with pytest.raises(RuntimeError):
        pipe.select_visible()
    pipe.prepare_view()
    with pytest.raises(RuntimeError):
        pipe.project_identities()
    pipe.select_visible()
    with pytest.raises(RuntimeError):
        pipe.select_window()
    pipe.project_identities()
    with pytest.raises(RuntimeError):
        pipe.render()
    pipe.select_window()
    with pytest.raises(RuntimeError):
        pipe.materialize()
    assert pipe.render().materialize() == "Turn 1 | TYPE=SPEECH | SPEAKER=Ada: visible"
