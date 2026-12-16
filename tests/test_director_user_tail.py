"""D-only code-guided diagnostics for the S14 tail, NOT Source differential fixtures.

The UPCOMING EVENT branch (non-blank hint), the "Narrator" forced reference (no reaction
line), several plugin lines and the empty-but-present direction tuple were read from Source
narrator.py 596..624 but were not exercised in the sealed S14 execution, whose probe fixtures
always had an empty hint. These tests make no reachability claim for the automatic probe.
"""

import pytest

from backend_logic.roles.director.prompts.user.scene.contracts import UserScene
from backend_logic.roles.director.prompts.user.tail.contracts import Input
from backend_logic.roles.director.prompts.user.tail.pipeline import Pipe
from backend_logic.roles.director.prompts.user.tail.run import run
from backend_logic.roles.director.references.forced.contracts import ForcedReference


def fixture(
    *,
    direction: tuple[str, ...] | None = None,
    hint: str = "",
    context: tuple[str, ...] = (),
    forced: str | None = None,
) -> Input:
    return Input(
        UserScene(["CURRENT MOODS:", "  NAME=Synthetic Ada | Mood: calm", ""]),
        direction,
        hint,
        context,
        ForcedReference(forced),
    )


def test_nothing_to_add_joins_the_scene_unchanged() -> None:
    initial = fixture()
    before = list(initial.scene.lines)
    result = run(initial)
    assert initial.scene.lines == before
    assert result.text == "\n".join(before)


@pytest.mark.parametrize("hint", ["", " ", " \t\n"])
def test_blank_hint_is_omitted(hint: str) -> None:
    initial = fixture(hint=hint)
    before = list(initial.scene.lines)
    run(initial)
    assert initial.scene.lines == before


def test_hint_is_stripped_and_indented_before_plugin_context() -> None:
    initial = fixture(hint="  \tSynthetic bell rings \n", context=("Synthetic plugin line",))
    run(initial)
    assert initial.scene.lines[3:] == [
        "UPCOMING EVENT (incorporate this into your narration):",
        "  Synthetic bell rings",
        "",
        "PLUGIN CONTEXT:",
        "  Synthetic plugin line",
        "",
    ]


def test_direction_is_verbatim_then_blank_and_empty_tuple_is_omitted() -> None:
    present = fixture(direction=("ROTEIRO (private direction; x):", "  Focus: Synthetic"))
    run(present)
    assert present.scene.lines[3:] == ["ROTEIRO (private direction; x):", "  Focus: Synthetic", ""]
    empty = fixture(direction=())
    run(empty)
    assert len(empty.scene.lines) == 3


def test_every_plugin_line_is_indented_in_order() -> None:
    initial = fixture(context=("first", "second"))
    run(initial)
    assert initial.scene.lines[3:] == ["PLUGIN CONTEXT:", "  first", "  second", ""]


def test_routing_for_a_character_requires_reaction_events() -> None:
    initial = fixture(forced="Synthetic Bo")
    run(initial)
    assert initial.scene.lines[3:] == [
        "ROUTING CONSTRAINT:",
        '  next_speakers is fixed as ["Synthetic Bo"].',
        "  perception_events must include what Synthetic Bo needs to react to right now.",
        "",
    ]


def test_routing_for_the_narrator_has_no_reaction_line() -> None:
    initial = fixture(forced="Narrator")
    run(initial)
    assert initial.scene.lines[3:] == [
        "ROUTING CONSTRAINT:",
        '  next_speakers is fixed as ["Narrator"].',
        "",
    ]


def test_sections_keep_the_source_order_and_share_the_scene_list() -> None:
    initial = fixture(
        direction=("ROTEIRO (private direction; x):",),
        hint="Synthetic event",
        context=("Synthetic plugin line",),
        forced="Synthetic Bo",
    )
    lines = initial.scene.lines
    result = run(initial)
    assert initial.scene.lines is lines
    headers = [line for line in lines if line and not line.startswith(" ")]
    assert headers == [
        "CURRENT MOODS:",
        "ROTEIRO (private direction; x):",
        "UPCOMING EVENT (incorporate this into your narration):",
        "PLUGIN CONTEXT:",
        "ROUTING CONSTRAINT:",
    ]
    assert result.text == "\n".join(lines) and lines[-1] == ""


def test_stages_cannot_be_skipped_or_repeated() -> None:
    with pytest.raises(RuntimeError):
        Pipe.get(fixture()).render_hint()
    with pytest.raises(RuntimeError):
        Pipe.get(fixture()).render_direction().render_plugin()
    with pytest.raises(RuntimeError):
        Pipe.get(fixture()).render_direction().render_hint().render_plugin().join()
    with pytest.raises(RuntimeError):
        Pipe.get(fixture()).render_direction().render_direction()
    with pytest.raises(RuntimeError):
        Pipe().render_direction()


def test_materialize_requires_the_join() -> None:
    pipe = Pipe.get(fixture()).render_direction().render_hint().render_plugin().render_routing()
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_replaced_scene_list_is_rejected() -> None:
    initial = fixture()
    pipe = Pipe.get(initial).render_direction()
    pipe.container.lines = list(initial.scene.lines)
    with pytest.raises(RuntimeError):
        pipe.render_hint()
