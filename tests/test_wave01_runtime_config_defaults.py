"""Actual defaults run; source oracle: src/config.py:20-37 and 235-244."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass

import pytest

from backend_logic.runtime.config.application.contracts import (
    AutoEventPolicy,
    AutonomousBeatLimit,
    CompactionPolicy,
    Probability,
    RecentTurnCount,
    StoryDirection,
    ThresholdPercent,
)
from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.defaults.pipeline import Pipe
from backend_logic.runtime.config.defaults.run import run
from backend_logic.runtime.config.providers.contracts import (
    ProviderExtension,
    ProviderId,
    ProviderSettings,
    Registry,
    SecretName,
)
from backend_logic.storage.files import JsonValue


@dataclass
class Spec:
    name: ProviderId
    document: JsonValue
    failure: RuntimeError | None = None
    calls: int = 0
    model_required: bool = False
    secret_fields: tuple[SecretName, ...] = ()
    requires_secret_when_active: bool = False

    def default_document(self) -> JsonValue:
        self.calls += 1
        if self.failure is not None:
            raise self.failure
        return self.document

    def validate_endpoint(self, api_base: str) -> None:
        raise AssertionError("defaults must not admit endpoints")

    def admit_extension(
        self, document: Mapping[str, JsonValue], *, common: ProviderSettings
    ) -> ProviderExtension:
        raise AssertionError("defaults must not admit extensions")


def prepared(registry: Registry) -> Pipe:
    return (
        Pipe.get(registry)
        .prepare_application(
            language="",
            compaction=CompactionPolicy(RecentTurnCount(1), True, ThresholdPercent(100)),
            auto_events=AutoEventPolicy(
                False, Probability(0.9), Probability(0.0), Probability(0.2)
            ),
            autonomous_burst_max_beats=AutonomousBeatLimit(24),
            direction=StoryDirection(False, True),
        )
        .encode_application()
    )


def test_run_matches_source_distribution_and_dynamic_provider_snapshot() -> None:
    local = Spec(ProviderId("llama_cpp"), {"model": "local", "nested": [1, False]})
    extension = Spec(ProviderId("custom_oauth"), {"model": "", "thinking_enabled": False})
    expected: dict[str, JsonValue] = {
        "schema_version": 2,
        "active_provider": "llama_cpp",
        "language": "Portuguese",
        "compaction_keep_recent_turns": 200,
        "automatic_compaction_enabled": False,
        "automatic_compaction_threshold_percent": 80,
        "auto_event_enabled": True,
        "auto_event_base_probability": 0.05,
        "auto_event_growth_per_quiet_turn": 0.12,
        "auto_event_max_probability": 0.85,
        "autonomous_burst_max_beats": 6,
        "roteiro_enabled": False,
        "character_roteiro_alignment_enabled": False,
        "providers": {"custom_oauth": extension.document, "llama_cpp": local.document},
    }

    result = run(Registry((extension, local)))

    assert result == expected
    assert extension.calls == local.calls == 1
    providers = result["providers"]
    assert isinstance(providers, dict)
    assert list(providers) == ["custom_oauth", "llama_cpp"]


def test_preparation_copies_policies_and_keeps_explicit_values() -> None:
    compaction = CompactionPolicy(RecentTurnCount(7), False, ThresholdPercent(90))
    events = AutoEventPolicy(False, Probability(0.9), Probability(0.0), Probability(0.2))
    direction = StoryDirection(False, True)
    pipe = Pipe()
    assert (
        pipe.prepare_application(
            language="  English  ",
            compaction=compaction,
            auto_events=events,
            autonomous_burst_max_beats=AutonomousBeatLimit(24),
            direction=direction,
        )
        is pipe
    )
    application = pipe.container.application
    assert application is not None
    assert application.compaction == compaction
    assert application.auto_events == events
    assert application.direction == direction

    compaction.keep_recent_turns = RecentTurnCount(1)
    events.base_probability = Probability(0.0)
    direction.character_alignment_enabled = False
    assert application.language == "  English  "
    assert application.compaction.keep_recent_turns == 7
    assert application.auto_events.base_probability == 0.9
    assert application.direction.character_alignment_enabled is True
    assert application.autonomous_burst_max_beats == 24


@pytest.mark.parametrize("names", [("llama_cpp", "llama_cpp"), ("llama_cpp", "")])
def test_invalid_registry_fails_before_reading_any_default(names: tuple[str, ...]) -> None:
    specs = tuple(Spec(ProviderId(name), {}) for name in names)
    with pytest.raises(ConfigError, match="^invalid_registry$"):
        run(Registry(specs))
    assert all(spec.calls == 0 for spec in specs)


@pytest.mark.parametrize("names", [(), ("grok",)])
def test_absent_distribution_provider_has_no_fallback(names: tuple[str, ...]) -> None:
    specs = tuple(Spec(ProviderId(name), {}) for name in names)
    with pytest.raises(ConfigError, match="^unknown_provider$"):
        run(Registry(specs))
    assert all(spec.calls == 0 for spec in specs)


def test_callback_failure_propagates_and_later_callbacks_are_not_read() -> None:
    failure = RuntimeError("synthetic adapter failure")
    local = Spec(ProviderId("llama_cpp"), {}, failure)
    later = Spec(ProviderId("later"), {})
    with pytest.raises(RuntimeError) as caught:
        run(Registry((local, later)))
    assert caught.value is failure
    assert local.calls == 1
    assert later.calls == 0


def test_raw_null_default_is_a_candidate_not_admitted_configuration() -> None:
    local = Spec(ProviderId("llama_cpp"), None)
    result = run(Registry((local,)))
    assert result["providers"] == {"llama_cpp": None}
    assert local.calls == 1


def test_materializations_are_detached_and_preserve_explicit_edge_values() -> None:
    nested: list[JsonValue] = ["original"]
    local = Spec(ProviderId("llama_cpp"), {"nested": nested})
    pipe = prepared(Registry((local,))).select_active(name=local.name)
    assert pipe.read_provider_default(spec=local) is pipe
    result = pipe.materialize(schema_version=2)
    before = deepcopy(result)
    assert result["language"] == ""
    assert result["auto_event_base_probability"] == 0.9
    assert result["auto_event_max_probability"] == 0.2
    assert result["auto_event_growth_per_quiet_turn"] == 0.0
    assert result["character_roteiro_alignment_enabled"] is True
    assert result["roteiro_enabled"] is False

    providers = result["providers"]
    assert isinstance(providers, dict)
    row = providers["llama_cpp"]
    assert isinstance(row, dict)
    values = row["nested"]
    assert isinstance(values, list)
    values.append("consumer edit")
    result["language"] = "consumer edit"
    assert nested == ["original"]
    assert pipe.materialize(schema_version=2) == before
    assert local.calls == 1
    nested.append("adapter edit")
    assert before["providers"] == {"llama_cpp": {"nested": ["original"]}}
    assert row["nested"] == ["original", "consumer edit"]


def test_incomplete_stages_fail_explicitly_without_default_callbacks() -> None:
    local = Spec(ProviderId("llama_cpp"), {})
    pipe = Pipe.get(Registry((local,)))
    with pytest.raises(RuntimeError, match="requires application policy"):
        pipe.encode_application()
    with pytest.raises(RuntimeError, match="requires registry and encoded application"):
        pipe.select_active(name=local.name)
    with pytest.raises(RuntimeError, match="require selected snapshot"):
        pipe.read_provider_default(spec=local)
    with pytest.raises(RuntimeError, match="requires complete application and registry"):
        pipe.materialize(schema_version=2)
    assert local.calls == 0


def test_materialize_rejects_missing_extra_or_unselected_provider_documents() -> None:
    local = Spec(ProviderId("llama_cpp"), {})
    pipe = prepared(Registry((local,)))
    with pytest.raises(RuntimeError, match="requires complete application and registry"):
        pipe.materialize(schema_version=2)
    pipe.select_active(name=local.name)
    with pytest.raises(RuntimeError, match="requires all snapshot default documents"):
        pipe.materialize(schema_version=2)
    pipe.read_provider_default(spec=local)
    pipe.container.provider_documents[ProviderId("unexpected")] = {}
    with pytest.raises(RuntimeError, match="requires all snapshot default documents"):
        pipe.materialize(schema_version=2)
    del pipe.container.provider_documents[ProviderId("unexpected")]
    pipe.container.active_provider = ProviderId("unselected")
    with pytest.raises(RuntimeError, match="requires all snapshot default documents"):
        pipe.materialize(schema_version=2)
