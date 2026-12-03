"""Private root serialization; child encoders alone are replaced by typed fixtures."""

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
from backend_logic.runtime.config.application.encode import run as application_encoder
from backend_logic.runtime.config.application.encode.contracts import Output as ApplicationFields
from backend_logic.runtime.config.contracts import ConfigError, Configuration
from backend_logic.runtime.config.encode.pipeline import Pipe
from backend_logic.runtime.config.encode.provider import run as provider_encoder
from backend_logic.runtime.config.encode.provider.contracts import PrivateProviderDocument
from backend_logic.runtime.config.encode.run import run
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
class UnusedExtension:
    thinking_enabled: bool = False

    def encode_fields(self) -> dict[str, JsonValue]:
        raise AssertionError("Only the child provider encoder owns extension serialization")

    def snapshot(self) -> Self:
        raise AssertionError("Private encoding must not snapshot domain records")


def configuration() -> Configuration:
    records: dict[ProviderId, ProviderRecord] = {}
    for name, model, secret in (("cloud", "model-a", "synthetic-key"), ("local", "", "")):
        provider = ProviderId(name)
        records[provider] = ProviderRecord(
            provider,
            ProviderSettings(
                "https://fixture.invalid",
                model,
                TokenCount(8192),
                TokenCount(700),
                TokenCount(200),
                WordCount(90),
                SentenceCount(3),
                TokenCount(500),
                TimeoutSeconds(45.5),
            ),
            {SecretName("api_key"): Secret(secret)},
            UnusedExtension(),
        )
    return Configuration(
        2,
        ApplicationSettings(
            "",
            CompactionPolicy(RecentTurnCount(17), False, ThresholdPercent(73)),
            AutoEventPolicy(False, Probability(0.0), Probability(0.25), Probability(1.0)),
            AutonomousBeatLimit(4),
            StoryDirection(False, True),
        ),
        ProviderId("cloud"),
        records,
    )


def application_fields() -> ApplicationFields:
    return {
        "language": "",
        "compaction_keep_recent_turns": RecentTurnCount(17),
        "automatic_compaction_enabled": False,
        "automatic_compaction_threshold_percent": ThresholdPercent(73),
        "auto_event_enabled": False,
        "auto_event_base_probability": Probability(0.0),
        "auto_event_growth_per_quiet_turn": Probability(0.25),
        "auto_event_max_probability": Probability(1.0),
        "autonomous_burst_max_beats": AutonomousBeatLimit(4),
        "roteiro_enabled": False,
        "character_roteiro_alignment_enabled": True,
    }


def provider_documents() -> dict[ProviderId, PrivateProviderDocument]:
    documents: dict[ProviderId, PrivateProviderDocument] = {}
    for name, model, secret in (("cloud", "model-a", "synthetic-key"), ("local", "", "")):
        documents[ProviderId(name)] = PrivateProviderDocument(
            {
                "api_base": "https://fixture.invalid",
                "model": model,
                "context_max": 8192,
                "max_tokens_narrator": 700,
                "max_tokens_character": 200,
                "narrator_min_words": 90,
                "character_max_sentences": 3,
                "summarizer_max_tokens": 500,
                "llm_timeout_seconds": 45.5,
                "api_key": secret,
                "thinking_enabled": False,
                "nested": {"modes": ["one", "two"]},
            }
        )
    return documents


def prepared() -> Pipe:
    # Valid mid-pipeline fixture: both child codecs have completed for every record.
    pipe = Pipe.get(configuration())
    pipe.container.application = application_fields()
    pipe.container.providers = provider_documents()
    return pipe


def test_real_run_composes_all_fields_and_preserves_private_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initial = configuration()
    fields = application_fields()
    documents = provider_documents()
    calls: list[str] = []

    def encode_application(value: ApplicationSettings) -> ApplicationFields:
        assert value is initial.application
        calls.append("application")
        return fields

    def encode_provider(value: ProviderRecord) -> PrivateProviderDocument:
        assert value is initial.providers[value.name]
        calls.append(value.name)
        return documents[value.name]

    monkeypatch.setattr(application_encoder, "run", encode_application)
    monkeypatch.setattr(provider_encoder, "run", encode_provider)
    document = run(initial)
    assert calls == ["application", "cloud", "local"]
    assert document == {
        "schema_version": 2,
        "active_provider": "cloud",
        **fields,
        "providers": documents,
    }
    expected_keys = ["schema_version", "active_provider"]
    expected_keys.extend(fields)
    expected_keys.append("providers")
    assert list(document) == expected_keys
    providers = document["providers"]
    assert isinstance(providers, dict)
    assert list(providers) == ["cloud", "local"]
    for name, secret in (("cloud", "synthetic-key"), ("local", "")):
        provider = providers[name]
        assert isinstance(provider, dict)
        assert provider["api_key"] == secret
        assert "api_key_configured" not in provider
    assert document["language"] == ""
    assert document["character_roteiro_alignment_enabled"] is True


def test_materialize_deeply_detaches_each_result() -> None:
    pipe = prepared()
    first = pipe.materialize()
    second = pipe.materialize()
    providers = first["providers"]
    assert isinstance(providers, dict)
    provider = providers["cloud"]
    assert isinstance(provider, dict)
    nested = provider["nested"]
    assert isinstance(nested, dict)
    modes = nested["modes"]
    assert isinstance(modes, list)
    modes.append("output mutation")
    provider["api_key"] = "changed"
    first["language"] = "changed"
    assert second == pipe.materialize()
    assert pipe.container.providers == provider_documents()
    assert pipe.container.application == application_fields()
    pipe.container.providers[ProviderId("cloud")]["model"] = "later mutation"
    assert second != pipe.materialize()


def test_missing_stages_and_mismatched_provider_coverage_fail() -> None:
    with pytest.raises(RuntimeError, match="input and application"):
        Pipe().materialize()
    with pytest.raises(RuntimeError, match="input and application"):
        Pipe.get(configuration()).materialize()
    missing = prepared()
    del missing.container.providers[ProviderId("local")]
    extra = prepared()
    extra.container.providers[ProviderId("unexpected")] = PrivateProviderDocument({})
    for pipe in (missing, extra):
        with pytest.raises(RuntimeError, match="exactly every encoded provider"):
            pipe.materialize()


def test_active_membership_required_even_with_no_providers() -> None:
    for empty in (False, True):
        pipe = prepared()
        initial = pipe.container.input
        assert initial is not None
        initial.active_provider = ProviderId("absent")
        if empty:
            initial.providers.clear()
            pipe.container.providers.clear()
        with pytest.raises(ConfigError) as caught:
            pipe.materialize()
        assert caught.value.code == "unknown_provider"
        assert caught.value.provider == ProviderId("absent")


def test_provider_identity_mismatch_fails_before_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected(value: ProviderRecord) -> PrivateProviderDocument:
        raise AssertionError("Mismatched identity reached the child")

    monkeypatch.setattr(provider_encoder, "run", unexpected)
    initial = configuration()
    pipe = Pipe.get(initial)
    with pytest.raises(ConfigError) as caught:
        pipe.encode_provider(
            name=ProviderId("local"), record=initial.providers[ProviderId("cloud")]
        )
    assert caught.value.code == "invalid_provider"
    assert not pipe.container.providers


def test_child_failure_propagates_without_encoding_later_providers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = ConfigError("invalid_extension", ProviderId("cloud"))
    calls: list[ProviderId] = []

    def encode_application(value: ApplicationSettings) -> ApplicationFields:
        return application_fields()

    def encode_provider(value: ProviderRecord) -> PrivateProviderDocument:
        calls.append(value.name)
        raise failure

    monkeypatch.setattr(application_encoder, "run", encode_application)
    monkeypatch.setattr(provider_encoder, "run", encode_provider)
    with pytest.raises(ConfigError) as caught:
        run(configuration())
    assert caught.value is failure
    assert calls == [ProviderId("cloud")]
