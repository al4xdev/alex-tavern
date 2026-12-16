"""Production snapshot stages with only the adapter-owned extension faked."""

from dataclasses import dataclass, replace
from typing import Self

import pytest

from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.active.snapshot.pipeline import Pipe
from backend_logic.runtime.config.active.snapshot.run import run
from backend_logic.runtime.config.application.contracts import (
    ApplicationSettings,
    AutoEventPolicy,
    AutonomousBeatLimit,
    CompactionPolicy,
    Probability,
    RecentTurnCount,
    StoryDirection,
    ThresholdPercent,
)
from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderRecord,
    ProviderSettings,
    Secret,
    SecretName,
    SentenceCount,
    TimeoutSeconds,
    TokenCount,
    WordCount,
)
from backend_logic.storage.files import JsonValue


@dataclass
class Extension:
    thinking_enabled: bool
    levels: list[int]
    fail: bool = False
    flip: bool = False

    def snapshot(self) -> Self:
        if self.fail:
            raise ValueError("synthetic-private-diagnostic")
        return replace(
            self,
            levels=list(self.levels),
            thinking_enabled=not self.thinking_enabled if self.flip else self.thinking_enabled,
        )

    def encode_fields(self) -> dict[str, JsonValue]:
        raise AssertionError("snapshot must not serialize adapter state")


def configured() -> ActiveConfiguration:
    return ActiveConfiguration(
        ApplicationSettings(
            language="Portuguese",
            compaction=CompactionPolicy(RecentTurnCount(41), True, ThresholdPercent(73)),
            auto_events=AutoEventPolicy(
                False, Probability(0.13), Probability(0.04), Probability(0.87)
            ),
            autonomous_burst_max_beats=AutonomousBeatLimit(9),
            direction=StoryDirection(False, True),
        ),
        ProviderRecord(
            name=ProviderId("fixture.provider"),
            settings=ProviderSettings(
                api_base="https://fixture.invalid/v1",
                model="fixture-model",
                context_max=TokenCount(12345),
                max_tokens_narrator=TokenCount(1345),
                max_tokens_character=TokenCount(345),
                narrator_min_words=WordCount(234),
                character_max_sentences=SentenceCount(7),
                summarizer_max_tokens=TokenCount(567),
                llm_timeout_seconds=TimeoutSeconds(12.5),
            ),
            secrets={
                SecretName("api_key"): Secret("synthetic-private-value"),
                SecretName("optional"): Secret(""),
            },
            extension=Extension(True, [2, 5]),
        ),
    )


def test_real_run_preserves_every_value_and_detaches_mutable_records() -> None:
    initial = configured()
    first, second = run(initial), run(initial)
    assert first == second == initial
    assert first is not second and first is not initial
    assert first.application is not initial.application
    assert first.application.compaction is not initial.application.compaction
    assert first.application.auto_events is not initial.application.auto_events
    assert first.application.direction is not initial.application.direction
    assert first.provider is not initial.provider
    assert first.provider.settings is not initial.provider.settings
    assert first.provider.secrets is not initial.provider.secrets
    for name, secret in initial.provider.secrets.items():
        assert first.provider.secrets[name] is not secret
    first_extension = first.provider.extension
    initial_extension = initial.provider.extension
    assert isinstance(first_extension, Extension)
    assert isinstance(initial_extension, Extension)
    assert first_extension is not initial_extension
    assert first_extension.levels is not initial_extension.levels

    first.application.language = "Spanish"
    first.application.compaction.keep_recent_turns = RecentTurnCount(8)
    first.application.auto_events.enabled = True
    first.application.direction.roteiro_enabled = True
    first.application.autonomous_burst_max_beats = AutonomousBeatLimit(1)
    first.provider.name = ProviderId("request-local")
    first.provider.settings.model = "request-local-model"
    first.provider.secrets[SecretName("api_key")].value = "request-local-secret"
    first.provider.secrets.pop(SecretName("optional"))
    first_extension.levels.append(99)
    first_extension.thinking_enabled = False
    assert second == initial == configured()


def test_empty_model_language_and_secret_map_are_not_defaulted() -> None:
    initial = configured()
    initial.application.language = ""
    initial.provider.settings.model = ""
    initial.provider.secrets.clear()
    initial.provider.extension = Extension(False, [])
    copied = run(initial)
    assert copied == initial
    assert copied.provider.secrets == {}
    assert copied.provider.secrets is not initial.provider.secrets
    assert copied.application.language == copied.provider.settings.model == ""
    assert copied.provider.extension.thinking_enabled is False


def test_extension_failure_is_translated_without_success_or_source_mutation() -> None:
    initial = configured()
    initial.provider.extension = Extension(True, [3], fail=True)
    pipe = Pipe.get(initial).detach_known_fields()
    with pytest.raises(ConfigError) as failure:
        pipe.snapshot_extension()
    assert failure.value.code == "invalid_extension"
    assert failure.value.provider == initial.provider.name
    assert isinstance(failure.value.__cause__, ValueError)
    assert str(failure.value) == "invalid_extension"
    assert pipe.container.extension is None
    assert pipe.container.snapshot_confirmed is None
    with pytest.raises(RuntimeError):
        pipe.materialize()
    assert initial.provider.extension == Extension(True, [3], fail=True)


def test_extension_cannot_change_known_thinking_policy() -> None:
    initial = configured()
    initial.provider.extension = Extension(False, [3], flip=True)
    pipe = Pipe.get(initial).detach_known_fields().snapshot_extension()
    with pytest.raises(ConfigError) as failure:
        pipe.confirm_snapshot()
    assert failure.value.code == "invalid_extension"
    assert failure.value.provider == initial.provider.name
    assert pipe.container.snapshot_confirmed is None
    with pytest.raises(RuntimeError):
        pipe.materialize()
    assert initial.provider.extension.thinking_enabled is False


def test_incomplete_stages_never_materialize_or_confirm() -> None:
    empty = Pipe()
    assert empty.container.input is None
    with pytest.raises(RuntimeError):
        empty.detach_known_fields()
    with pytest.raises(RuntimeError):
        empty.snapshot_extension()
    with pytest.raises(RuntimeError):
        empty.confirm_snapshot()
    with pytest.raises(RuntimeError):
        empty.materialize()

    pipe = Pipe.get(configured()).detach_known_fields()
    with pytest.raises(RuntimeError):
        pipe.confirm_snapshot()
    pipe.snapshot_extension()
    with pytest.raises(RuntimeError):
        pipe.materialize()
    pipe.confirm_snapshot()
    output = pipe.materialize()
    assert output.application is pipe.container.application
    assert output.provider.settings is pipe.container.settings
    assert output.provider.secrets is pipe.container.secrets
    assert output.provider.extension is pipe.container.extension
    pipe.container.application = None
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_confirmation_requires_core_fields_even_when_extension_exists() -> None:
    pipe = Pipe.get(configured())
    pipe.container.extension = Extension(True, [2, 5])
    with pytest.raises(RuntimeError):
        pipe.confirm_snapshot()
    assert pipe.container.snapshot_confirmed is None
