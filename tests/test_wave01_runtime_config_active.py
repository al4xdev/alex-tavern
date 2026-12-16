"""Production selection/materialization; only the out-of-scope snapshot child is faked."""

from copy import deepcopy
from dataclasses import dataclass
from typing import Self

import pytest

from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.active.pipeline import Pipe
from backend_logic.runtime.config.active.run import run
from backend_logic.runtime.config.active.snapshot import run as snapshotting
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
from backend_logic.runtime.config.contracts import ConfigError, Configuration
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

    def snapshot(self) -> Self:
        raise AssertionError("selection must leave extension copying to its child")

    def encode_fields(self) -> dict[str, JsonValue]:
        raise AssertionError("selection must not serialize provider data")


def configuration(*, empty_model: bool = False) -> Configuration:
    application = ApplicationSettings(
        language="",
        compaction=CompactionPolicy(RecentTurnCount(37), False, ThresholdPercent(64)),
        auto_events=AutoEventPolicy(True, Probability(0.2), Probability(0.1), Probability(0.8)),
        autonomous_burst_max_beats=AutonomousBeatLimit(9),
        direction=StoryDirection(False, True),
    )
    settings = ProviderSettings(
        api_base="https://fixture.invalid/v1",
        model="" if empty_model else "selected-model",
        context_max=TokenCount(8192),
        max_tokens_narrator=TokenCount(1200),
        max_tokens_character=TokenCount(700),
        narrator_min_words=WordCount(80),
        character_max_sentences=SentenceCount(5),
        summarizer_max_tokens=TokenCount(900),
        llm_timeout_seconds=TimeoutSeconds(45.5),
    )
    selected = ProviderRecord(
        ProviderId("addon.selected"),
        settings,
        {} if empty_model else {SecretName("api_key"): Secret("synthetic-private-value")},
        Extension(True, [3, 8]),
    )
    inactive = ProviderRecord(
        ProviderId("first-but-inactive"),
        deepcopy(settings),
        {SecretName("api_key"): Secret("inactive-private-value")},
        Extension(False, [99]),
    )
    return Configuration(
        2, application, selected.name, {inactive.name: inactive, selected.name: selected}
    )


def test_real_run_selects_exact_provider_and_returns_child_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current = configuration()
    before = deepcopy(current)
    calls: list[ActiveConfiguration] = []
    snapshots: list[ActiveConfiguration] = []

    def snapshot(initial: ActiveConfiguration) -> ActiveConfiguration:
        assert initial.application is current.application
        assert initial.provider is current.providers[current.active_provider]
        calls.append(initial)
        detached = deepcopy(initial)
        snapshots.append(detached)
        return detached

    monkeypatch.setattr(snapshotting, "run", snapshot)
    output = run(current)
    assert len(calls) == 1
    assert output is snapshots[0]
    assert output is not calls[0]
    assert output.application == before.application
    assert output.provider == before.providers[before.active_provider]
    output.application.language = "call-local"
    output.application.compaction.keep_recent_turns = RecentTurnCount(1)
    output.provider.settings.model = "call-local-model"
    output.provider.secrets[SecretName("api_key")].value = "call-local-secret"
    extension = output.provider.extension
    assert isinstance(extension, Extension)
    extension.levels.append(42)
    assert current == before


def test_empty_oauth_model_and_secrets_are_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    current = configuration(empty_model=True)

    def snapshot(initial: ActiveConfiguration) -> ActiveConfiguration:
        return deepcopy(initial)

    monkeypatch.setattr(snapshotting, "run", snapshot)
    output = run(current)
    assert output.provider.settings.model == ""
    assert output.provider.secrets == {}
    assert output.application.language == ""
    assert output.application.direction == StoryDirection(False, True)


def test_unknown_active_never_falls_back_or_calls_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    current = configuration()
    current.active_provider = ProviderId("not-registered")

    def unexpected(initial: ActiveConfiguration) -> ActiveConfiguration:
        raise AssertionError("snapshot must not run after failed selection")

    monkeypatch.setattr(snapshotting, "run", unexpected)
    with pytest.raises(ConfigError) as failure:
        run(current)
    assert failure.value.code == "unknown_provider"
    current.providers.clear()
    with pytest.raises(ConfigError) as empty_failure:
        run(current)
    assert empty_failure.value.code == "unknown_provider"


def test_map_identity_mismatch_fails_without_changing_input() -> None:
    current = configuration()
    current.providers[current.active_provider].name = ProviderId("different-name")
    before = deepcopy(current)
    pipe = Pipe.get(current)
    with pytest.raises(ConfigError) as failure:
        pipe.select_provider()
    assert failure.value.code == "invalid_provider"
    assert failure.value.provider == current.active_provider
    assert pipe.container.selection is None
    assert pipe.container.snapshot is None
    assert current == before


def test_snapshot_error_propagates_without_partial_result(monkeypatch: pytest.MonkeyPatch) -> None:
    current = configuration()
    before = deepcopy(current)
    error = ConfigError("invalid_extension", current.active_provider)
    calls: list[ActiveConfiguration] = []

    def failing(initial: ActiveConfiguration) -> ActiveConfiguration:
        calls.append(initial)
        raise error

    monkeypatch.setattr(snapshotting, "run", failing)
    pipe = Pipe.get(current).select_provider()
    with pytest.raises(ConfigError) as failure:
        pipe.snapshot_configuration()
    assert failure.value is error
    assert len(calls) == 1
    assert pipe.container.snapshot is None
    with pytest.raises(RuntimeError, match="completed snapshot"):
        pipe.materialize()
    assert current == before


def test_preconditions_and_borrowed_selection_cannot_materialize() -> None:
    empty = Pipe()
    with pytest.raises(RuntimeError, match="admitted configuration"):
        empty.select_provider()
    with pytest.raises(RuntimeError, match="selected provider"):
        empty.snapshot_configuration()
    with pytest.raises(RuntimeError, match="completed snapshot"):
        empty.materialize()
    pipe = Pipe.get(configuration()).select_provider()
    with pytest.raises(RuntimeError, match="completed snapshot"):
        pipe.materialize()
    pipe.container.snapshot = pipe.container.selection
    with pytest.raises(RuntimeError, match="borrowed selection"):
        pipe.materialize()


def test_materialize_reuses_snapshot_without_repeating_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[ActiveConfiguration] = []

    def snapshot(initial: ActiveConfiguration) -> ActiveConfiguration:
        calls.append(initial)
        return deepcopy(initial)

    monkeypatch.setattr(snapshotting, "run", snapshot)
    pipe = Pipe.get(configuration()).select_provider().snapshot_configuration()
    first = pipe.materialize()
    assert pipe.materialize() is first
    assert len(calls) == 1
