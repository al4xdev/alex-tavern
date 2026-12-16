"""Broader branches are STATIC Source coverage, not executed Source parity."""

from copy import deepcopy
from dataclasses import replace

import pytest
from test_director_capture_source_s5_observations import source_input_slice

from backend_logic.roles.director.planning.direction.describe.contracts import Input
from backend_logic.roles.director.planning.direction.describe.pipeline import Pipe
from backend_logic.roles.director.planning.direction.describe.run import run
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.direction.contracts import Act, Direction
from backend_logic.world.fronts.contracts import FrontStatus
from backend_logic.world.fronts.validate.contracts import Input as GraphInput
from backend_logic.world.fronts.validate.run import run as validate_graph
from backend_logic.world.physical.receipts import PhysicalCondition


def initial_input() -> Input:
    source = source_input_slice("populated-control")
    return Input(None, source.front_state, source.characters, source.front_id)


def test_none_empty_catalog_and_current_act_exact_authored_text() -> None:
    source = source_input_slice("no-front")
    initial = Input(None, source.front_state, source.characters, None)
    assert run(initial) == (
        "ROTEIRO (private direction; never reveal it or script anyone's choices):",
        "  Front catalog (organization only, not a shared beat):",
    )
    direction = Direction(
        '  É "assim"\n— KEEP frontA',
        [
            Act("private1", "First", "hidden", 3, "hidden"),
            Act("private2", "Second\\\n", "hidden", 4, "hidden"),
        ],
        1,
        0,
    )
    populated = replace(initial, direction=direction)
    before = deepcopy(populated)
    assert run(populated)[1:4] == (
        '  Premise:   É "assim"\n— KEEP frontA',
        "  Act 1: First",
        "  Act 2 (current): Second\\\n",
    )
    assert populated == before


def test_catalog_preserves_front_participant_order_and_omits_closed_and_beats() -> None:
    initial = replace(initial_input(), front_id=None)
    first, second = initial.front_state.fronts
    first.status = "suspended"
    first.beats[0].status = "suspended"
    initial.characters[ActorId("C3")] = deepcopy(initial.characters[ActorId("C2")])
    initial.characters[ActorId("C3")].mind.name = "Synthetic Cé"
    first.participants = [ActorId("C2"), ActorId("C3")]
    closed = deepcopy(second)
    closed.front_id = "private-closed"
    closed.status = "closed"
    closed.label = "Hidden closed label"
    closed.beats = []
    initial.front_state.fronts.append(closed)
    validate_graph(GraphInput(initial.front_state, frozenset(initial.characters), frozenset()))
    before = deepcopy(initial)
    assert run(initial)[1:] == (
        "  Front catalog (organization only, not a shared beat):",
        "    Synthetic balcony [suspended]: A synthetic bell waits; "
        "participants: Synthetic Bo, Synthetic Cé",
        "    Synthetic alcove [active]: A synthetic letter waits; participants: Synthetic Ada",
    )
    assert initial == before


def test_local_first_active_beat_and_no_mutation() -> None:
    initial = initial_input()
    selected = initial.front_state.fronts[1]
    active = selected.beats[0]
    inactive = replace(
        deepcopy(active),
        beat_id="inactive",
        status="completed",
        objective="Hidden",
        evidence_event_ids=["eventA"],
    )
    later = replace(
        deepcopy(active),
        beat_id="later",
        status="abandoned",
        objective="Not first",
        disposition_reason="Superseded local objective",
    )
    selected.beats = [inactive, active, later]
    active.resolutions_elapsed = 6
    validate_graph(GraphInput(initial.front_state, frozenset(initial.characters), frozenset()))
    before = deepcopy(initial)
    assert run(initial) == (
        "ROTEIRO (private direction; never reveal it or script anyone's choices):",
        "  Focus: Synthetic alcove; situation: A synthetic letter waits",
        "  Participants: Synthetic Ada",
        "  Local objective: Consider the letter",
        "  Exit condition: The letter question is settled",
        "  Local resolutions: 6/6; budget exhaustion is not success.",
    )
    assert initial == before
    active.status = "completed"
    active.evidence_event_ids = ["eventA"]
    validate_graph(GraphInput(initial.front_state, frozenset(initial.characters), frozenset()))
    assert len(run(initial)) == 3


def test_unadmitted_physical_conditions_renderer_diagnostic_only() -> None:
    """Outside physical admission: no registry/receipts, and current-mode attainment.

    Only characterize Source's formatting/boolean expression, not valid world state.
    """
    initial = initial_input()
    beat = initial.front_state.fronts[1].beats[0]
    beat.physical_conditions = [
        PhysicalCondition("Portão público", "aperture", "open", "attained"),
        PhysicalCondition("Caixa", "security", "locked", "attained"),
        PhysicalCondition("Vela", "resource", "spent", "current"),
    ]
    beat.attained_conditions = [
        deepcopy(beat.physical_conditions[0]),
        beat.physical_conditions[2],
    ]
    before = deepcopy(initial)
    assert run(initial)[-3:] == (
        "  Physical condition: Portão público.aperture=open; "
        "mode=attained; recorded attainment=True",
        "  Physical condition: Caixa.security=locked; mode=attained; recorded attainment=False",
        "  Physical condition: Vela.resource=spent; mode=current; recorded attainment=False",
    )
    assert initial == before


@pytest.mark.parametrize("status", ("closed", "suspended"))
def test_focus_rejects_nonactive(status: FrontStatus) -> None:
    initial = initial_input()
    initial.front_state.fronts[1].status = status
    before = deepcopy(initial)
    with pytest.raises(ValueError, match="known active front"):
        run(initial)
    assert initial == before


def test_unknown_focus_missing_participant_and_stage_guards() -> None:
    initial = initial_input()
    with pytest.raises(ValueError, match="known active front"):
        run(replace(initial, front_id="unknown"))
    with pytest.raises(KeyError):
        run(replace(initial, characters={}))
    pipe = Pipe.get(initial)
    with pytest.raises(RuntimeError):
        pipe.describe_front()
    with pytest.raises(RuntimeError):
        pipe.describe_beat()
    with pytest.raises(RuntimeError):
        pipe.materialize()
    with pytest.raises(RuntimeError):
        Pipe().describe_global()
    # Enter at the beat boundary using actual successful preceding stages.
    pipe.describe_global().describe_front()
    assert pipe.container.selected is initial.front_state.fronts[1]
    assert pipe.describe_beat().materialize() == run(initial)
    with pytest.raises(RuntimeError):
        pipe.describe_beat()
