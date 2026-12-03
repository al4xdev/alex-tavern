"""S10 standalone diagnostics do not establish admission/reachability through Send."""

from copy import deepcopy
from typing import Literal

import pytest
from local_capture_fakes import LocalCase, local_state

from backend_logic.roles.director.references.capture import run as capturing
from backend_logic.roles.director.references.capture.contracts import Input as CaptureInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.roles.director.references.forced import run as forcing
from backend_logic.roles.director.references.forced.contracts import Input
from backend_logic.roles.director.references.forced.pipeline import Pipe
from backend_logic.world.characters.contracts import ActorId


@pytest.mark.parametrize(
    ("case", "identity", "expected", "rejected"),
    (
        ("no-front", None, None, False),
        ("no-front", "Narrator", "Narrator", False),
        ("no-front", ActorId("C2"), "Synthetic Bo", False),
        ("no-front", ActorId("unknown"), None, True),
        ("enriched-no-front", ActorId("C2"), None, True),
    ),
)
def test_observed_standalone_diagnostics(
    case: LocalCase,
    identity: ActorId | Literal["Narrator"] | None,
    expected: str | None,
    rejected: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = local_state(case)
    before = deepcopy(state)
    references = capturing.run(CaptureInput(state.characters, state.scene))
    initial = Input(references, identity)
    baseline = deepcopy(initial)
    calls: list[tuple[References, str]] = []
    returns: list[str] = []
    real_public = References.public

    def public(receiver: References, selected: str) -> str:
        calls.append((receiver, selected))
        result = real_public(receiver, selected)
        returns.append(result)
        return result

    monkeypatch.setattr(References, "public", public)
    if rejected:
        with pytest.raises(ValueError, match="^Forced actor is not present$"):
            forcing.run(initial)
        assert calls == []
    else:
        result = forcing.run(initial)
        assert result.public_reference == expected
        if identity is None or identity == "Narrator":
            assert calls == [] and returns == []
            assert result.public_reference is identity
        else:
            assert len(calls) == 1 and calls[0][0] is references
            assert calls[0][1] is identity
            assert result.public_reference is returns[0]
    assert initial.references is references and initial.identity is identity
    assert initial == baseline and state == before


def test_declared_inconsistent_references_defer_to_public_authority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Defensive direct construction only: capture owns admission, not this leaf.
    references = References((), (ActorId("C2"),))
    initial = Input(references, ActorId("C2"))
    calls: list[tuple[References, str]] = []
    real_public = References.public

    def public(receiver: References, identity: str) -> str:
        calls.append((receiver, identity))
        return real_public(receiver, identity)

    monkeypatch.setattr(References, "public", public)
    pipe = Pipe.get(initial)
    with pytest.raises(ValueError, match="^Unknown canonical actor reference$"):
        pipe.resolve()
    assert calls == [(references, ActorId("C2"))] and calls[0][0] is references
    assert pipe.container.input is initial and pipe.container.forced is None


def test_missing_input_unfinished_and_resolved_none() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="requires input"):
        pipe.resolve()
    with pytest.raises(RuntimeError, match="has not been resolved"):
        pipe.materialize()
    initial = Input(References((), ()), None)
    pipe = Pipe.get(initial)
    with pytest.raises(RuntimeError, match="has not been resolved"):
        pipe.materialize()
    assert pipe.resolve() is pipe
    result = pipe.materialize()
    assert result.public_reference is None
    assert pipe.container.forced is result and pipe.container.input is initial
    assert pipe.materialize() is result
