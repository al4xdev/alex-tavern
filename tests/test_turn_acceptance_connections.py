"""Source runner1451–1486, with schema33 pending groups distinguished from acceptance."""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest
from session_state_fakes import case

from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.sessions.turn.acceptance import run as accepting
from backend_logic.sessions.turn.acceptance.contracts import (
    Input,
    NeedsFinalization,
    NoInputAccepted,
)
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.contracts import InputTexts, ResolvedInput, Routing
from backend_logic.sessions.turn.prepare.contracts import PreparedInput
from backend_logic.world.characters.contracts import ActorId


@pytest.mark.parametrize("resolutions", [0, 1, 3])
@pytest.mark.parametrize("has_text", [False, True])
def test_actual_pending_group_is_not_itself_acceptance(resolutions: int, has_text: bool) -> None:
    before = case("acceptance", 5, "private").state
    anchor = deepcopy(before.history.inputs[0].before)
    anchor.narrative_tick = 1
    anchor.turns_since_injected_event = 1
    anchor.perspectives = deepcopy(before.character_perspectives)
    text = "only input text" if has_text else ""
    move = ResolvedInput(
        InputTexts(text, "", "", ""), Routing(None, not has_text, None), None, None, ()
    )
    rows = [HistoryRecord(ActorId("C1"), text, "speech", False, None, "zone")] if has_text else []
    frame = PreparedInput(before, 5, 2, anchor, move, rows)
    draft = drafting.run(DraftInput(frame, None))
    # The caller simulates admitted resolution effects; no model proposal confers acceptance.
    draft.state.narrative_tick += resolutions
    unchanged = deepcopy(draft)
    result = accepting.run(Input(draft, resolutions))
    if has_text or resolutions:
        assert result == NeedsFinalization(planning_required=bool(resolutions))
    else:
        assert isinstance(result, NoInputAccepted)
    assert draft == unchanged and before.history.current_turn_number == 1
    assert draft.state.revision == 5  # Finalization/publication still absent.


@pytest.mark.parametrize("fault", ["revision", "anchor", "group", "binding", "count", "bool"])
def test_invalid_resolution_handoff_fails_before_finalization(
    fault: Literal["revision", "anchor", "group", "binding", "count", "bool"],
) -> None:
    before = case("binding", 5, "private").state
    anchor = deepcopy(before.history.inputs[0].before)
    anchor.narrative_tick = 1
    anchor.turns_since_injected_event = 1
    anchor.perspectives = deepcopy(before.character_perspectives)
    move = ResolvedInput(InputTexts("", "", "", ""), Routing(None, True, None), None, None, ())
    draft = drafting.run(DraftInput(PreparedInput(before, 5, 2, anchor, move, []), None))
    count = 1
    if fault == "revision":
        draft.state.revision += 1
    elif fault == "anchor":
        draft.state.history.inputs[-1].before.narrative_tick += 1
    elif fault == "group":
        draft.state.history.inputs.pop()
    elif fault == "binding":
        draft.state.history.inputs[-1].automatic_compaction_checkpoint_id = "unexpected"
    elif fault == "count":
        count = -1
    else:
        count = True
    initial = replace(Input(draft, 1), accepted_resolution_count=count)
    unchanged = deepcopy(initial)
    with pytest.raises(ValueError):
        accepting.run(initial)
    assert initial == unchanged
