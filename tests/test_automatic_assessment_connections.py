"""Advisory automatic-compaction assessment preserves the original probe arithmetic."""

from dataclasses import dataclass
from typing import Literal

import pytest

from backend_logic.llm.estimate.contracts import CharacterCount, EstimatedTokens, PromptEstimate
from backend_logic.llm.request.contracts import Message
from backend_logic.runtime.config.application.contracts import ThresholdPercent
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.automatic.assess.contracts import Disabled, Input, Measured
from backend_logic.sessions.compaction.automatic.assess.pipeline import Pipe
from backend_logic.sessions.compaction.automatic.assess.run import run
from backend_logic.storage.files import JsonValue


@dataclass
class Probe:
    messages: tuple[Message, ...] = (Message("system", "abc"), Message("user", "de"))
    calls: int = 0

    def build(self) -> tuple[Message, ...]:
        self.calls += 1
        return self.messages


class ForbiddenProbe:
    def build(self) -> tuple[Message, ...]:
        raise AssertionError("Disabled or invalid policy must not build a prompt")


def policy(context: int = 5, output: int = 3, percent: int = 80, *, enabled: bool = True) -> Input:
    return Input(enabled, TokenCount(context), TokenCount(output), ThresholdPercent(percent))


def test_disabled_is_lazy_even_when_unused_budgets_are_invalid() -> None:
    result = run(policy(0, -1, 101, enabled=False), probe=ForbiddenProbe())
    assert isinstance(result, Disabled) and result.kind == "disabled"


@pytest.mark.parametrize("bad", [None, 0, 1, "false", [], {}])
def test_enabled_requires_an_actual_bool_before_any_probe(bad: JsonValue) -> None:
    initial = policy()
    object.__setattr__(initial, "enabled", bad)
    with pytest.raises(ValueError) as caught:
        run(initial, probe=ForbiddenProbe())
    assert str(caught.value) == "Invalid automatic assessment policy"


@pytest.mark.parametrize("field", ["context_max", "output_tokens"])
@pytest.mark.parametrize("bad", [None, True, False, 0, -1, 1.0, "12", [], {}])
def test_enabled_budgets_are_positive_nonbool_integers(
    field: Literal["context_max", "output_tokens"], bad: JsonValue
) -> None:
    initial = policy()
    object.__setattr__(initial, field, bad)
    with pytest.raises(ValueError) as caught:
        run(initial, probe=ForbiddenProbe())
    assert str(caught.value) == "Invalid automatic assessment policy"


@pytest.mark.parametrize("bad", [None, True, False, 0, -1, 101, 80.0, "80", [], {}])
def test_threshold_percent_has_closed_integer_range(bad: JsonValue) -> None:
    initial = policy()
    object.__setattr__(initial, "threshold_percent", bad)
    with pytest.raises(ValueError) as caught:
        run(initial, probe=ForbiddenProbe())
    assert str(caught.value) == "Invalid automatic assessment policy"


@pytest.mark.parametrize(
    ("context", "output", "percent", "threshold", "reached"),
    [
        (10, 3, 80, 8, False),
        (5, 3, 80, 4, True),
        (4, 3, 80, 3, True),
        (101, 79, 80, 80, True),
        (101, 78, 80, 80, False),
        (1, 1, 1, 0, True),
        (100, 1, 1, 1, True),
        (100, 99, 100, 100, True),
        # Source divides with float, then int(): this is NOT integer division.
        (9007199254740993, 9007199254740991, 100, 9007199254740992, True),
    ],
)
def test_real_probe_estimator_and_exact_source_comparison(
    context: int, output: int, percent: int, threshold: int, reached: bool
) -> None:
    probe = Probe()
    initial = policy(context, output, percent)
    measured = run(initial, probe=probe)
    assert isinstance(measured, Measured)
    assert probe.calls == 1
    assert measured.prompt == PromptEstimate(CharacterCount(5), EstimatedTokens(1))
    assert measured.reserved_output == output
    assert measured.estimated_context == 1 + output
    assert measured.threshold == threshold
    assert measured.reached is reached
    assert measured.kind == "measured"
    assert initial == policy(context, output, percent)
    assert probe.messages == (Message("system", "abc"), Message("user", "de"))


def test_measurement_is_pre_gateway_and_reserves_configured_output_not_thinking_floor() -> None:
    result = run(policy(), probe=Probe())
    assert isinstance(result, Measured)
    assert result.prompt.characters == 5
    assert result.reserved_output == 3
    assert result.estimated_context == 4
    assert result.reached is True
    # No language, punctuation, schema fallback or provider budget transformation is owned here.
    assert result.prompt.basis == "content_characters_div4"


def test_empty_probe_has_zero_estimate_but_keeps_output_reservation() -> None:
    probe = Probe(())
    result = run(policy(context=100, output=80), probe=probe)
    assert isinstance(result, Measured)
    assert result.prompt.characters == 0 and result.prompt.tokens == 0
    assert result.estimated_context == 80
    assert result.reserved_output == result.threshold == 80
    assert result.reached is True and probe.calls == 1


def test_unicode_probe_is_measured_without_utf8_byte_or_frame_overhead() -> None:
    probe = Probe((Message("system", "ação"), Message("user", "😀e\u0301")))
    result = run(policy(context=10, output=3), probe=probe)
    assert isinstance(result, Measured)
    assert result.prompt.characters == 7 and result.prompt.tokens == 1
    assert result.estimated_context == 4 and result.reached is False


def test_threshold_overflow_fails_fixed_without_fabricating_measurement() -> None:
    probe = Probe()
    pipe = Pipe.get(policy(context=10**400)).select_policy().build_probe(probe=probe).estimate()
    with pytest.raises(ValueError) as caught:
        pipe.compare()
    assert str(caught.value) == "Automatic assessment threshold cannot be represented"
    assert caught.value.__suppress_context__ is True
    assert probe.calls == 1 and pipe.container.estimate is not None
    assert pipe.container.output is None
    with pytest.raises(RuntimeError):
        pipe.materialize()


class FailingProbe:
    def build(self) -> tuple[Message, ...]:
        raise LookupError("probe unavailable")


def test_probe_failure_propagates_without_retry_or_success_receipt() -> None:
    with pytest.raises(LookupError, match="^probe unavailable$"):
        run(policy(), probe=FailingProbe())


def test_assessment_stage_guards_and_disabled_terminal_are_explicit() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError):
        pipe.select_policy()
    with pytest.raises(RuntimeError):
        pipe.compare()
    with pytest.raises(RuntimeError):
        pipe.materialize()
    disabled = Pipe.get(policy(enabled=False)).select_policy()
    with pytest.raises(RuntimeError):
        disabled.build_probe(probe=ForbiddenProbe())
    with pytest.raises(RuntimeError):
        disabled.compare()
    assert isinstance(disabled.materialize(), Disabled)
    enabled = Pipe.get(policy()).select_policy()
    with pytest.raises(RuntimeError):
        enabled.compare()
    with pytest.raises(RuntimeError):
        enabled.materialize()
