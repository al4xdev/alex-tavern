"""Production public-config segments; pending secret-text admission is not mocked away."""

from dataclasses import dataclass
from typing import Self

import pytest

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
from backend_logic.runtime.config.application.encode import run as application
from backend_logic.runtime.config.application.encode.contracts import Output as ApplicationFields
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
from backend_logic.runtime.config.public.pipeline import Pipe
from backend_logic.runtime.config.public.provider import run as projecting
from backend_logic.runtime.config.public.provider.contracts import PublicProviderDocument
from backend_logic.runtime.config.public.run import run
from backend_logic.storage.files import JsonValue


@dataclass
class Extension:
    thinking_enabled: bool = False

    def snapshot(self) -> Self:
        return type(self)(self.thinking_enabled)

    def encode_fields(self) -> dict[str, JsonValue]:
        return {"thinking_enabled": self.thinking_enabled}


def configuration() -> Configuration:
    name = ProviderId("synthetic")
    return Configuration(
        schema_version=2,
        application=ApplicationSettings(
            language="",
            compaction=CompactionPolicy(RecentTurnCount(17), False, ThresholdPercent(72)),
            auto_events=AutoEventPolicy(True, Probability(0.1), Probability(0.2), Probability(0.8)),
            autonomous_burst_max_beats=AutonomousBeatLimit(4),
            direction=StoryDirection(False, True),
        ),
        active_provider=name,
        providers={
            name: ProviderRecord(
                name,
                ProviderSettings(
                    "https://synthetic.invalid",
                    "fixture-model",
                    TokenCount(2048),
                    TokenCount(256),
                    TokenCount(128),
                    WordCount(40),
                    SentenceCount(3),
                    TokenCount(100),
                    TimeoutSeconds(5.5),
                ),
                {SecretName("api_key"): Secret("SYNTHETIC_PRIVATE")},
                Extension(),
            )
        },
    )


def application_fields(settings: ApplicationSettings) -> ApplicationFields:
    """Typed child fixture, leaving parent composition under test unchanged."""
    return {
        "language": settings.language,
        "compaction_keep_recent_turns": settings.compaction.keep_recent_turns,
        "automatic_compaction_enabled": settings.compaction.automatic_enabled,
        "automatic_compaction_threshold_percent": settings.compaction.threshold_percent,
        "auto_event_enabled": settings.auto_events.enabled,
        "auto_event_base_probability": settings.auto_events.base_probability,
        "auto_event_growth_per_quiet_turn": settings.auto_events.growth_per_quiet_turn,
        "auto_event_max_probability": settings.auto_events.max_probability,
        "autonomous_burst_max_beats": settings.autonomous_burst_max_beats,
        "roteiro_enabled": settings.direction.roteiro_enabled,
        "character_roteiro_alignment_enabled": settings.direction.character_alignment_enabled,
    }


def projected_provider(record: ProviderRecord) -> PublicProviderDocument:
    return PublicProviderDocument(
        {
            "model": record.settings.model,
            "api_key_configured": bool(record.secrets[SecretName("api_key")].value),
            "fixture_metadata": {"labels": ["one", "two"]},
        }
    )


def prepared() -> Pipe:
    """Valid post-child segment: application and every provider have been projected."""
    initial = configuration()
    pipe = Pipe.get(initial)
    pipe.container.application = application_fields(initial.application)
    pipe.container.providers = {
        name: projected_provider(record) for name, record in initial.providers.items()
    }
    return pipe


def test_composition_preserves_flat_fields_and_detaches_nested_documents() -> None:
    pipe = prepared()
    assert pipe.compose() is pipe
    document = pipe.container.document
    assert document is not None
    assert document == {
        **application_fields(configuration().application),
        "schema_version": 2,
        "active_provider": ProviderId("synthetic"),
        "providers": {
            ProviderId("synthetic"): projected_provider(
                configuration().providers[ProviderId("synthetic")]
            )
        },
    }
    name = ProviderId("synthetic")
    metadata = document["providers"][name]["fixture_metadata"]
    assert isinstance(metadata, dict)
    labels = metadata["labels"]
    assert isinstance(labels, list)
    labels.append("changed")
    assert pipe.container.providers[name]["fixture_metadata"] == {"labels": ["one", "two"]}
    document["language"] = "changed"
    assert pipe.container.application is not None
    assert pipe.container.application["language"] == ""
    assert pipe.container.input is not None
    assert pipe.container.input.application.language == ""
    assert (
        pipe.container.input.providers[name].secrets[SecretName("api_key")].value
        == "SYNTHETIC_PRIVATE"
    )
    assert pipe.container.public_admitted is None


def test_composition_rejects_missing_input_or_application() -> None:
    with pytest.raises(RuntimeError, match="configuration and application"):
        Pipe().compose()
    with pytest.raises(RuntimeError, match="configuration and application"):
        Pipe.get(configuration()).compose()


def test_composition_requires_exact_provider_set_and_active_membership() -> None:
    pipe = prepared()
    pipe.container.providers.clear()
    with pytest.raises(RuntimeError, match="exactly the configured providers"):
        pipe.compose()
    pipe = prepared()
    pipe.container.providers[ProviderId("extra")] = PublicProviderDocument({})
    with pytest.raises(RuntimeError, match="exactly the configured providers"):
        pipe.compose()
    pipe = prepared()
    assert pipe.container.input is not None
    pipe.container.input.active_provider = ProviderId("missing")
    with pytest.raises(ConfigError) as caught:
        pipe.compose()
    assert caught.value.code == "unknown_provider"
    assert caught.value.provider == ProviderId("missing")
    assert pipe.container.document is None


def test_recomposition_invalidates_prior_admission_even_on_failure() -> None:
    pipe = prepared().compose()
    pipe.container.public_admitted = True
    pipe.compose()
    assert pipe.container.public_admitted is None
    pipe.container.public_admitted = True
    pipe.container.providers.clear()
    with pytest.raises(RuntimeError):
        pipe.compose()
    assert pipe.container.public_admitted is None
    assert pipe.container.document is None
    with pytest.raises(RuntimeError, match="verified complete"):
        pipe.materialize()


def test_materialization_requires_document_and_admission_and_detaches_output() -> None:
    pipe = Pipe()
    pipe.container.public_admitted = True
    with pytest.raises(RuntimeError, match="verified complete"):
        pipe.materialize()
    pipe = prepared().compose()
    with pytest.raises(RuntimeError, match="verified complete"):
        pipe.materialize()
    # Mid-pipeline fixture of the terminal contract, not an implementation of admission.
    pipe.container.public_admitted = True
    first = pipe.materialize()
    second = pipe.materialize()
    assert first == second
    assert first is not second
    first["providers"][ProviderId("synthetic")]["model"] = "changed"
    assert second["providers"][ProviderId("synthetic")]["model"] == "fixture-model"
    assert pipe.container.document == second


def test_real_run_admits_a_document_without_secret_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(application, "run", application_fields)
    monkeypatch.setattr(projecting, "run", projected_provider)
    public = run(configuration())
    assert public["providers"][ProviderId("synthetic")]["api_key_configured"] is True
    assert "SYNTHETIC_PRIVATE" not in repr(public)


@pytest.mark.parametrize(
    "leak",
    [
        {"fixture_metadata": {"labels": ["x-SYNTHETIC_PRIVATE-y"]}},
        {"fixture_metadata": {"SYNTHETIC_PRIVATE": 1}},
        {"api_key": "redacted"},
    ],
)
def test_verify_public_rejects_secret_text_or_name_anywhere(leak: dict[str, JsonValue]) -> None:
    pipe = prepared()
    name = ProviderId("synthetic")
    pipe.container.providers[name] = PublicProviderDocument(
        {**pipe.container.providers[name], **leak}
    )
    pipe.compose()
    with pytest.raises(ConfigError) as caught:
        pipe.verify_public()
    assert caught.value.code == "unsafe_public_projection"
    assert "SYNTHETIC_PRIVATE" not in str(caught.value)
    assert pipe.container.public_admitted is None


def test_verify_public_rejects_secret_text_in_application_language() -> None:
    pipe = prepared()
    assert pipe.container.application is not None
    pipe.container.application["language"] = "pt SYNTHETIC_PRIVATE"
    pipe.compose()
    with pytest.raises(ConfigError, match="unsafe_public_projection"):
        pipe.verify_public()
    pipe.container.application["language"] = "pt"
    assert pipe.compose().verify_public().container.public_admitted is True


def test_provider_identity_and_child_failure_prevent_public_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initial = configuration()
    record = initial.providers[initial.active_provider]
    pipe = Pipe.get(initial)
    with pytest.raises(ConfigError) as caught:
        pipe.project_provider(name=ProviderId("other"), record=record)
    assert caught.value.code == "invalid_provider"
    assert pipe.container.providers == {}

    def failing_provider(record: ProviderRecord) -> PublicProviderDocument:
        raise ConfigError("unsafe_public_projection", record.name)

    monkeypatch.setattr(projecting, "run", failing_provider)
    with pytest.raises(ConfigError) as failed:
        pipe.project_provider(name=record.name, record=record)
    assert failed.value.code == "unsafe_public_projection"
    assert pipe.container.providers == {}
    assert pipe.container.document is None
