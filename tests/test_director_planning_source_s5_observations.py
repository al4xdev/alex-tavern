"""Frozen SourceS5 lines, with observed focus supplied (not recomputed).

Original segment05-result-02.json actual_lines57–67,203–220,357–374,511–528.
No Source runtime imports, file reads, providers or message builder here. These
are planning strings, not effective prompts or a full-turn parity assertion.
"""

from copy import deepcopy

import pytest
from test_director_capture_source_s5_observations import Case, observed_context, source_input_slice

from backend_logic.roles.director.planning import run as planning
from backend_logic.roles.director.planning.contracts import Input


def observed_director_lines(case: Case) -> tuple[str, str]:
    if case == "no-front":
        return "PENDING DECISIONS IN THIS FRONT:", '{"front": null, "decisions": []}'
    if case == "populated-control":
        return (
            "PENDING DECISIONS IN THIS FRONT:",
            '{"front": "Synthetic alcove", "decisions": ['
            '{"actor_ref": "Synthetic Ada", "front": "Synthetic alcove", '
            '"question": "Open the letter?", "depends_on_events": ["The noticed letter"]}, '
            '{"actor_ref": "Synthetic Ada", "front": null, "question": "Keep the letter?", '
            '"depends_on_events": ["The noticed letter"]}]}',
        )
    return (
        "PENDING DECISIONS IN THIS FRONT:",
        '{"front": "Synthetic balcony", "decisions": ['
        '{"actor_ref": "Synthetic Bo", "front": "Synthetic balcony", '
        '"question": "Ring the bell?", "depends_on_events": ["The noticed bell"]}, '
        '{"actor_ref": "Synthetic Bo", "front": null, "question": "Leave the balcony?", '
        '"depends_on_events": ["The noticed bell"]}]}',
    )


def observed_direction_lines(case: Case) -> tuple[str, ...] | None:
    if case == "no-front":
        return None
    if case == "populated-control":
        return (
            "ROTEIRO (private direction; never reveal it or script anyone's choices):",
            "  Focus: Synthetic alcove; situation: A synthetic letter waits",
            "  Participants: Synthetic Ada",
            "  Local objective: Consider the letter",
            "  Exit condition: The letter question is settled",
            "  Local resolutions: 0/6; budget exhaustion is not success.",
        )
    return (
        "ROTEIRO (private direction; never reveal it or script anyone's choices):",
        "  Focus: Synthetic balcony; situation: A synthetic bell waits",
        "  Participants: Synthetic Bo",
        "  Local objective: Consider the bell",
        "  Exit condition: The bell question is settled",
        "  Local resolutions: 0/6; budget exhaustion is not success.",
    )


@pytest.mark.parametrize("case", ("no-front", "populated-control", "forced-other", "skip-first"))
def test_real_planning_matches_frozen_source_strings(case: Case) -> None:
    initial = Input(source_input_slice(case), None, ())
    before = deepcopy(initial)
    actual = planning.run(initial)
    assert actual.decision_context == observed_context(case)
    assert actual.director_lines == observed_director_lines(case)
    assert actual.direction_lines == observed_direction_lines(case)
    assert initial == before
    # Scoped to these synthetic observations, not a generic authored-text sanitizer.
    text = "\n".join(actual.director_lines + (actual.direction_lines or ()))
    for private_marker in (
        "C1",
        "C2",
        "frontA",
        "frontB",
        "eventA",
        "eventB",
        "eventSilent",
        "localA",
        "localB",
        "globalC1",
        "globalC2",
        "Player",
        "Synthetic Ada body",
        "Synthetic Bo body",
    ):
        assert private_marker not in text
    # After-baseline diagnostic mutation of discarded input, not a world effect.
    for character in initial.capture.characters.values():
        character.mind.name = "Changed name"
    for front in initial.capture.front_state.fronts:
        front.label = "Changed label"
        for beat in front.beats:
            beat.objective = "Changed objective"
    for decision in initial.capture.front_state.decisions:
        decision.question = "Changed question"
    assert actual.decision_context == observed_context(case)
    assert actual.director_lines == observed_director_lines(case)
    assert actual.direction_lines == observed_direction_lines(case)
