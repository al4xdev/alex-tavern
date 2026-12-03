"""Pure system-text parity against frozen actual S8 returns, not model behavior."""

from collections.abc import Callable
from hashlib import sha256
from pathlib import Path

import pytest

from backend_logic.roles.director.prompts.system.contracts import Input
from backend_logic.roles.director.prompts.system.pipeline import Pipe
from backend_logic.roles.director.prompts.system.run import run


@pytest.mark.parametrize(
    ("names", "directives", "golden", "digest", "size"),
    (
        (
            ("Synthetic Ada", "Synthetic Bo"),
            "",
            "base",
            "4a43eb82d17326c4c070fe8479ab2da4e0e3428d80979b7793de1b467958aa02",
            14226,
        ),
        (
            ("Synthetic Ada", "Synthetic Bo"),
            " \t\n",
            "base",
            "4a43eb82d17326c4c070fe8479ab2da4e0e3428d80979b7793de1b467958aa02",
            14226,
        ),
        (
            ("Synthetic Ada",),
            "",
            "single",
            "fe15e9c28d9be052ebedf17fdb482441e4ed7a75569ea2d42fe626f57fc037b2",
            14212,
        ),
        (
            ("Synthetic Ada", "Synthetic Bo"),
            "Synthetic private direction",
            "mixed",
            "274cf4902283267117cb61cff5293c48ec245f6cbc69119e7f8400a63313b41d",
            14318,
        ),
        (
            ("Synthetic Ada", "Synthetic Bo"),
            " \tSynthetic wrapped direction \n",
            "wrapped",
            "4485e2799d9a57116bddad5be4923b6261c657b4a029be9d733815e77b46d485",
            14318,
        ),
    ),
)
def test_actual_frozen_system_returns(
    names: tuple[str, ...], directives: str, golden: str, digest: str, size: int
) -> None:
    expected = (
        Path(__file__).parent / "fixtures/director_system_s8" / f"{golden}.txt"
    ).read_bytes()
    assert sha256(expected).hexdigest() == digest and len(expected) == size
    initial = Input(names, directives)
    actual = run(initial)
    assert actual.encode("utf-8") == expected
    assert initial == Input(names, directives)
    if directives.strip():
        assert actual.index("\nWORLD DIRECTIVES") < actual.index("\nPRIVATE THOUGHTS AND CANON")
        assert f"\n{directives.strip()}\n\nPRIVATE THOUGHTS" in actual
    else:
        assert "\nWORLD DIRECTIVES" not in actual
    assert actual.index("\nPRIVATE THOUGHTS") < actual.index("\nSILENT SCENE BLOCKING")
    assert actual.index("\nSILENT SCENE BLOCKING") < actual.index("\nATTENTION AND STATUS")
    assert actual.index("\nATTENTION AND STATUS") < actual.index("\nTIME COMPRESSION")


def test_container_progress_and_raw_directives() -> None:
    initial = Input(("Synthetic Bo", "Synthetic Ada"), " \tline one\n  line two \n")
    pipe = Pipe.get(initial)
    assert pipe.container.input is initial
    assert pipe.container.speakers is None and pipe.container.prompt is None
    assert pipe.container.directives is None and not pipe.container.complete
    assert pipe.join_names() is pipe
    assert pipe.container.speakers == "Synthetic Bo, Synthetic Ada"
    assert pipe.open_prompt() is pipe
    assert pipe.container.prompt is not None
    assert "Each entry is one of: Synthetic Bo, Synthetic Ada.\n" in pipe.container.prompt
    assert "PRIVATE THOUGHTS AND CANON" not in pipe.container.prompt
    assert pipe.append_directives() is pipe
    assert pipe.container.directives == "line one\n  line two"
    assert not pipe.container.complete
    with pytest.raises(RuntimeError, match="has not completed"):
        pipe.materialize()
    assert pipe.append_closing_rules() is pipe
    assert pipe.container.complete
    assert pipe.materialize() == run(initial)
    assert initial.narrator_directives == " \tline one\n  line two \n"


def test_empty_roster_is_only_a_helper_case_not_an_admitted_send() -> None:
    assert "Each entry is one of: .\n" in run(Input((), ""))


@pytest.mark.parametrize(
    ("step", "message"),
    (
        (Pipe.join_names, "input is missing"),
        (Pipe.open_prompt, "roster is missing"),
        (Pipe.append_directives, "opening is missing"),
        (Pipe.append_closing_rules, "directives stage is missing"),
    ),
)
def test_missing_stage_fails_explicitly(step: Callable[[Pipe], Pipe], message: str) -> None:
    with pytest.raises(RuntimeError, match=message):
        step(Pipe())


def test_skipping_stages_is_not_an_empty_directive_branch() -> None:
    pipe = Pipe.get(Input(("Synthetic Ada",), ""))
    with pytest.raises(RuntimeError, match="roster is missing"):
        pipe.open_prompt()
    pipe.join_names()
    with pytest.raises(RuntimeError, match="opening is missing"):
        pipe.append_directives()
    pipe.open_prompt()
    with pytest.raises(RuntimeError, match="directives stage is missing"):
        pipe.append_closing_rules()
    pipe.append_directives()
    assert pipe.container.directives == ""
    pipe.append_closing_rules()
    assert pipe.materialize() == run(Input(("Synthetic Ada",), ""))
