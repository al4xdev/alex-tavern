"""Production request run/materialize; only the child snapshot boundary is faked."""

from copy import deepcopy
from dataclasses import dataclass
from typing import Self

import pytest

from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.active.request.pipeline import Pipe
from backend_logic.runtime.config.active.request.run import run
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
        raise AssertionError("request materialization must not copy the extension itself")

    def encode_fields(self) -> dict[str, JsonValue]:
        raise AssertionError("request defaults must not serialize private configuration")


def configuration(*, oauth: bool = False) -> ActiveConfiguration:
    return ActiveConfiguration(
        ApplicationSettings(
            language="" if oauth else "Portuguese",
            compaction=CompactionPolicy(RecentTurnCount(40), False, ThresholdPercent(75)),
            auto_events=AutoEventPolicy(True, Probability(0.1), Probability(0.2), Probability(0.8)),
            autonomous_burst_max_beats=AutonomousBeatLimit(4),
            direction=StoryDirection(False, True),
        ),
        ProviderRecord(
            name=ProviderId("fixture.oauth" if oauth else "fixture.cloud"),
            settings=ProviderSettings(
                api_base="https://fixture.invalid/api",
                model="" if oauth else "configured-model",
                context_max=TokenCount(8192),
                max_tokens_narrator=TokenCount(1024),
                max_tokens_character=TokenCount(768),
                narrator_min_words=WordCount(80),
                character_max_sentences=SentenceCount(5),
                summarizer_max_tokens=TokenCount(512),
                llm_timeout_seconds=TimeoutSeconds(42.5),
            ),
            secrets={} if oauth else {SecretName("api_key"): Secret("synthetic-private-value")},
            extension=Extension(not oauth, [2, 5]),
        ),
    )


def test_run_brands_child_snapshot_without_overrides_or_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    supplied: list[ActiveConfiguration] = []
    snapshots: list[ActiveConfiguration] = []

    def snapshot(initial: ActiveConfiguration) -> ActiveConfiguration:
        supplied.append(initial)
        detached = deepcopy(initial)
        snapshots.append(detached)
        return detached

    monkeypatch.setattr(snapshotting, "run", snapshot)
    for oauth in (False, True):
        active = configuration(oauth=oauth)
        supplied.clear()
        snapshots.clear()
        first = run(active)
        second = run(active)
        assert len(supplied) == len(snapshots) == 2
        assert supplied[0] is active and supplied[1] is active
        assert first is snapshots[0] and second is snapshots[1]
        assert first == second == active
        assert first is not second and first is not active
        assert first.provider.settings.model == ("" if oauth else "configured-model")
        assert first.provider.settings.api_base == "https://fixture.invalid/api"
        assert first.provider.extension.thinking_enabled is (not oauth)
        assert first.application.language == ("" if oauth else "Portuguese")
        assert first.application.direction == StoryDirection(False, True)
        if oauth:
            assert first.provider.secrets == {}
        else:
            assert first.provider.secrets[SecretName("api_key")].value == "synthetic-private-value"
            first.provider.secrets[SecretName("api_key")].value = "request-local-value"
        first.provider.settings.model = "request-local-model"
        first.application.compaction.automatic_enabled = True
        first.application.language = "request-local-language"
        extension = first.provider.extension
        assert isinstance(extension, Extension)
        extension.levels.append(99)
        assert second == active
        assert first != active


def test_materialize_requires_completed_snapshot() -> None:
    for pipe in (Pipe(), Pipe.get(configuration())):
        with pytest.raises(RuntimeError, match="require completed snapshot"):
            pipe.materialize()


def test_materialize_reuses_completed_snapshot_without_recopied_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = configuration()
    detached = deepcopy(active)
    pipe = Pipe.get(active)
    pipe.container.snapshot = detached

    def forbidden_snapshot(initial: ActiveConfiguration) -> ActiveConfiguration:
        raise AssertionError("materialize must not repeat the snapshot child")

    monkeypatch.setattr(snapshotting, "run", forbidden_snapshot)
    assert pipe.materialize() is detached
    assert pipe.materialize() is detached
    assert pipe.container.input is active
    assert pipe.container.snapshot is detached
    assert detached == active


def test_snapshot_failure_propagates_without_defaults_or_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = configuration()
    before = deepcopy(active)
    error = ValueError("synthetic snapshot failure")
    supplied: list[ActiveConfiguration] = []

    def failing_snapshot(initial: ActiveConfiguration) -> ActiveConfiguration:
        supplied.append(initial)
        raise error

    monkeypatch.setattr(snapshotting, "run", failing_snapshot)
    with pytest.raises(ValueError) as failure:
        run(active)
    assert failure.value is error
    assert len(supplied) == 1 and supplied[0] is active
    assert active == before

    pipe = Pipe.get(active)
    with pytest.raises(ValueError):
        pipe.snapshot_configuration()
    assert pipe.container.snapshot is None
    with pytest.raises(RuntimeError, match="require completed snapshot"):
        pipe.materialize()
    assert len(supplied) == 2


def test_snapshot_requires_input_before_calling_child(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden_snapshot(initial: ActiveConfiguration) -> ActiveConfiguration:
        raise AssertionError("child must not run without active configuration")

    monkeypatch.setattr(snapshotting, "run", forbidden_snapshot)
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="require active configuration"):
        pipe.snapshot_configuration()
    assert pipe.container.input is None and pipe.container.snapshot is None
