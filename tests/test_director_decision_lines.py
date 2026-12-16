"""Static Source decision projection branches; no original runtime execution."""

from copy import deepcopy
from dataclasses import replace

import pytest

from backend_logic.roles.director.planning.decisions.capture.contracts import (
    CapturedDecision,
    DecisionContext,
)
from backend_logic.roles.director.planning.decisions.describe.pipeline import Pipe
from backend_logic.roles.director.planning.decisions.describe.run import run
from backend_logic.world.characters.contracts import ActorId


def context() -> DecisionContext:
    actor = ActorId("private-actor")
    return DecisionContext(
        7,
        3,
        "private-front",
        'Salão "azul"',
        ((actor, "Ágata"),),
        (
            CapturedDecision(
                "private-local",
                "private-front",
                actor,
                'Dizer "olá"?\nNão mudar \\ texto.',
                ("event", "blank", "private-global"),
            ),
            CapturedDecision("private-global", None, actor, "Depois?", ()),
        ),
        (("event", "Uma ação"), ("blank", "")),
    )


def test_exact_order_unicode_escaping_and_only_truthy_event_references() -> None:
    initial = context()
    before = deepcopy(initial)
    lines = run(initial)
    assert lines == (
        "PENDING DECISIONS IN THIS FRONT:",
        '{"front": "Salão \\"azul\\"", "decisions": '
        '[{"actor_ref": "Ágata", "front": "Salão \\"azul\\"", '
        '"question": "Dizer \\"olá\\"?\\nNão mudar \\\\ texto.", '
        '"depends_on_events": ["Uma ação"]}, '
        '{"actor_ref": "Ágata", "front": null, "question": "Depois?", '
        '"depends_on_events": []}]}',
    )
    assert "private-" not in lines[1]
    assert initial == before


def test_empty_and_authored_text_are_not_normalized() -> None:
    empty = DecisionContext(0, 0, None, None, (), (), ())
    assert run(empty)[1] == '{"front": null, "decisions": []}'
    initial = context()
    prose = "  private-actor — KEEP Case\n"
    submitted = replace(
        initial, pending=(replace(initial.pending[0], question=prose), initial.pending[1])
    )
    pipe = Pipe.get(submitted).index_references().project_pending()
    assert pipe.container.pending[0]["question"] == prose
    assert run(submitted)[1].count("private-actor") == 1


def test_unadmitted_dependencies_diagnostic_only() -> None:
    """Outside graph admission: missing/repeated deps and blank-only public labels.

    This characterizes the projection helper, not successful capture admission.
    """
    initial = context()
    submitted = replace(
        initial,
        pending=(
            replace(
                initial.pending[0],
                depends_on=("event", "missing", "blank", "private-global", "event", "spaces"),
            ),
            initial.pending[1],
        ),
        event_references=initial.event_references + (("spaces", " "),),
    )
    pipe = Pipe.get(submitted).index_references().project_pending()
    assert pipe.container.pending[0]["depends_on_events"] == ["Uma ação", "Uma ação", " "]


def test_missing_actor_raises_without_canonical_fallback() -> None:
    initial = replace(context(), actors=())
    with pytest.raises(KeyError, match="private-actor"):
        run(initial)


def test_valid_midpipeline_fixture_and_stage_guards() -> None:
    initial = context()
    pipe = Pipe.get(initial)
    with pytest.raises(RuntimeError):
        pipe.project_pending()
    with pytest.raises(RuntimeError):
        pipe.render()
    with pytest.raises(RuntimeError):
        pipe.materialize()
    # This is precisely the successful index stage's typed state.
    pipe.container.names = dict(initial.actors)
    pipe.container.events = dict(initial.event_references)
    pipe.container.indexed = True
    assert pipe.project_pending().render().materialize() == run(initial)
    with pytest.raises(RuntimeError):
        pipe.project_pending()
    with pytest.raises(RuntimeError):
        Pipe().index_references()
