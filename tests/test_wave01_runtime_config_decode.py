"""Exercise the production decoder; only its two admission children are replaced."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Self

import pytest

from backend_logic.runtime.config.application import run as application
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
from backend_logic.runtime.config.contracts import ConfigError, ErrorCode
from backend_logic.runtime.config.decode.pipeline import Pipe
from backend_logic.runtime.config.decode.run import run
from backend_logic.runtime.config.providers.admit import run as admitting
from backend_logic.runtime.config.providers.admit.contracts import Input
from backend_logic.runtime.config.providers.contracts import (
    ProviderExtension,
    ProviderId,
    ProviderRecord,
    ProviderSettings,
    ProviderSpec,
    Registry,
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
    thinking_enabled: bool = False

    def encode_fields(self) -> dict[str, JsonValue]:
        return {"thinking_enabled": self.thinking_enabled}

    def snapshot(self) -> Self:
        return deepcopy(self)


@dataclass
class Spec:
    name: ProviderId
    document: dict[str, JsonValue]
    record: ProviderRecord
    secret_fields: tuple[SecretName, ...]
    requires_secret_when_active: bool
    model_required: bool = False
    defaults_calls: int = 0

    def default_document(self) -> JsonValue:
        self.defaults_calls += 1
        return deepcopy(self.document)

    def validate_endpoint(self, api_base: str) -> None:
        raise AssertionError("endpoint policy belongs to the child outside this test")

    def admit_extension(
        self, document: Mapping[str, JsonValue], *, common: ProviderSettings
    ) -> ProviderExtension:
        raise AssertionError("extension policy belongs to the child outside this test")


def make_spec(name: str, *, required: bool = False) -> Spec:
    identity = ProviderId(name)
    settings = ProviderSettings(
        api_base=f"https://{name}.example",
        model="fixture-model",
        context_max=TokenCount(8192),
        max_tokens_narrator=TokenCount(1024),
        max_tokens_character=TokenCount(512),
        narrator_min_words=WordCount(100),
        character_max_sentences=SentenceCount(4),
        summarizer_max_tokens=TokenCount(2048),
        llm_timeout_seconds=TimeoutSeconds(60.0),
    )
    secrets = (
        {SecretName("key"): Secret("synthetic-key"), SecretName("tenant"): Secret("fixture-tenant")}
        if required
        else {}
    )
    record = ProviderRecord(identity, settings, secrets, Extension())
    return Spec(
        identity,
        {"model": settings.model, "api_base": settings.api_base},
        record,
        tuple(secrets),
        required,
    )


def application_settings() -> ApplicationSettings:
    return ApplicationSettings(
        "Portuguese",
        CompactionPolicy(RecentTurnCount(200), False, ThresholdPercent(80)),
        AutoEventPolicy(True, Probability(0.05), Probability(0.12), Probability(0.85)),
        AutonomousBeatLimit(6),
        StoryDirection(False, False),
    )


def document_for(active: Spec, *provided: Spec) -> dict[str, JsonValue]:
    return {
        "schema_version": 2,
        "language": "Portuguese",
        "compaction_keep_recent_turns": 200,
        "automatic_compaction_enabled": False,
        "automatic_compaction_threshold_percent": 80,
        "active_provider": active.name,
        "providers": {spec.name: deepcopy(spec.document) for spec in provided},
    }


def install_children(
    monkeypatch: pytest.MonkeyPatch, specs: tuple[Spec, ...], events: list[str]
) -> None:
    def admit_application(initial: JsonValue) -> ApplicationSettings:
        events.append("application")
        assert isinstance(initial, dict)
        assert initial["language"] == "Portuguese"
        return application_settings()

    def provider(initial: Input, *, spec: ProviderSpec) -> ProviderRecord:
        events.append(str(initial.name))
        expected = next(item for item in specs if item.name == initial.name)
        assert spec is expected
        if initial.document is None:
            raise ConfigError("invalid_provider", initial.name)
        assert initial.document == expected.document
        return expected.record

    monkeypatch.setattr(application, "run", admit_application)
    monkeypatch.setattr(admitting, "run", provider)


@pytest.mark.parametrize("oauth_active", [False, True])
def test_real_run_selects_dynamic_providers_defaults_only_missing_and_omits_unknown(
    monkeypatch: pytest.MonkeyPatch, oauth_active: bool
) -> None:
    cloud = make_spec("cloud", required=True)
    oauth = make_spec("addon.oauth")
    defaulted = make_spec("local")
    if oauth_active:
        cloud.record.secrets[SecretName("key")].value = ""
    active = oauth if oauth_active else cloud
    document = document_for(active, cloud, oauth)
    rows = document["providers"]
    assert isinstance(rows, dict)
    rows["removed-addon"] = None
    before = deepcopy(document)
    events: list[str] = []
    install_children(monkeypatch, (cloud, oauth, defaulted), events)

    result = run(document, registry=Registry((cloud, oauth, defaulted)))

    assert result.schema_version == 2
    assert result.active_provider == active.name
    assert result.application == application_settings()
    assert list(result.providers) == [cloud.name, oauth.name, defaulted.name]
    assert result.providers[cloud.name] is cloud.record
    assert result.providers[oauth.name].secrets == {}
    assert result.providers[defaulted.name].settings.model == "fixture-model"
    assert events == ["application", "cloud", "addon.oauth", "local"]
    assert [spec.defaults_calls for spec in (cloud, oauth, defaulted)] == [0, 0, 1]
    assert document == before


@pytest.mark.parametrize("value", [None, [], "private-input", 1, True])
def test_nonobject_is_rejected_without_echoing_input(value: JsonValue) -> None:
    pipe = Pipe.get(value)
    with pytest.raises(ConfigError) as failure:
        pipe.require_object()
    assert failure.value.code == "invalid_document"
    assert str(failure.value) == "invalid_document"
    assert pipe.container.document is None


def test_ingress_is_deeply_detached_and_containers_are_per_invocation() -> None:
    document: dict[str, JsonValue] = {"nested": {"list": ["before"]}}
    pipe = Pipe.get(document).require_object()
    nested = document["nested"]
    assert isinstance(nested, dict)
    values = nested["list"]
    assert isinstance(values, list)
    values.append("after")
    assert pipe.container.document == {"nested": {"list": ["before"]}}
    assert pipe.container.input is document
    assert Pipe().container.providers is not Pipe().container.providers


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("active_provider", None, "unknown_provider"),
        ("active_provider", [], "unknown_provider"),
        ("active_provider", " cloud ", "unknown_provider"),
        ("active_provider", "unknown", "unknown_provider"),
        ("providers", None, "invalid_document"),
        ("providers", [], "invalid_document"),
    ],
)
def test_registry_rejects_malformed_selection_before_any_provider(
    monkeypatch: pytest.MonkeyPatch, field: str, value: JsonValue, expected: ErrorCode
) -> None:
    cloud = make_spec("cloud")
    document = document_for(cloud)
    document[field] = value
    events: list[str] = []
    install_children(monkeypatch, (cloud,), events)
    with pytest.raises(ConfigError) as failure:
        run(document, registry=Registry((cloud,)))
    assert failure.value.code == expected
    assert events == ["application"]
    assert cloud.defaults_calls == 0


@pytest.mark.parametrize("duplicate", [False, True])
def test_registry_requires_unique_nonempty_identity(
    monkeypatch: pytest.MonkeyPatch, duplicate: bool
) -> None:
    spec = make_spec("cloud" if duplicate else "")
    registry = Registry((spec, spec) if duplicate else (spec,))
    events: list[str] = []
    install_children(monkeypatch, (spec,), events)
    with pytest.raises(ConfigError) as failure:
        run(document_for(spec), registry=registry)
    assert failure.value.code == "invalid_registry"
    assert events == ["application"]


def test_null_provider_is_not_replaced_by_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = make_spec("cloud")
    document = document_for(spec)
    document["providers"] = {spec.name: None}
    events: list[str] = []
    install_children(monkeypatch, (spec,), events)
    with pytest.raises(ConfigError) as failure:
        run(document, registry=Registry((spec,)))
    assert failure.value.code == "invalid_provider"
    assert spec.defaults_calls == 0
    assert events == ["application", "cloud"]


@pytest.mark.parametrize("missing", [False, True])
def test_active_requires_every_declared_secret_but_never_authenticates(
    monkeypatch: pytest.MonkeyPatch, missing: bool
) -> None:
    spec = make_spec("cloud", required=True)
    if missing:
        del spec.record.secrets[SecretName("tenant")]
    else:
        spec.record.secrets[SecretName("tenant")].value = ""
    events: list[str] = []
    install_children(monkeypatch, (spec,), events)
    with pytest.raises(ConfigError) as failure:
        run(document_for(spec, spec), registry=Registry((spec,)))
    assert failure.value.code == "active_secret_required"
    assert failure.value.provider == spec.name
    assert failure.value.code == "active_secret_required"
    assert str(failure.value).endswith("requires its secret fields before it can be activated")
    assert events == ["application", "cloud"]


def test_required_policy_with_no_secret_fields_is_vacuously_satisfied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = make_spec("oauth")
    spec.requires_secret_when_active = True
    events: list[str] = []
    install_children(monkeypatch, (spec,), events)
    assert run(document_for(spec, spec), registry=Registry((spec,))).active_provider == spec.name


def test_child_record_identity_is_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = make_spec("cloud")
    spec.record.name = ProviderId("other")
    events: list[str] = []
    install_children(monkeypatch, (spec,), events)
    with pytest.raises(ConfigError) as failure:
        run(document_for(spec, spec), registry=Registry((spec,)))
    assert failure.value.code == "invalid_provider"


def test_child_failure_stops_processing_and_preserves_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = make_spec("cloud")
    later = make_spec("later")
    events: list[str] = []
    install_children(monkeypatch, (spec, later), events)
    error = ConfigError("endpoint_rejected", spec.name)

    def reject(initial: Input, *, spec: ProviderSpec) -> ProviderRecord:
        assert initial.name == spec.name
        events.append(str(initial.name))
        raise error

    monkeypatch.setattr(admitting, "run", reject)
    with pytest.raises(ConfigError) as failure:
        run(document_for(spec, spec), registry=Registry((spec, later)))
    assert failure.value is error
    assert events == ["application", "cloud"]
    assert later.defaults_calls == 0


def test_stage_guards_and_exact_registry_coverage_do_not_materialize_partial_config() -> None:
    spec = make_spec("cloud", required=True)
    later = make_spec("later")
    registry = Registry((spec, later))
    pipe = Pipe.get(document_for(spec, spec)).require_object()
    with pytest.raises(RuntimeError):
        pipe.resolve_registry(registry=registry)
    with pytest.raises(RuntimeError):
        pipe.admit_active_secrets(registry=registry)
    with pytest.raises(RuntimeError):
        pipe.materialize(schema_version=2)
    pipe.container.application = application_settings()
    pipe.resolve_registry(registry=registry)
    pipe.container.providers[spec.name] = spec.record
    with pytest.raises(RuntimeError, match="complete registry coverage"):
        pipe.admit_active_secrets(registry=registry)
    assert pipe.container.active_secrets_admitted is None
    pipe.container.providers[later.name] = later.record
    assert pipe.admit_active_secrets(registry=registry) is pipe
    assert pipe.materialize(schema_version=2).active_provider == spec.name
    spec.record.secrets[SecretName("key")].value = ""
    with pytest.raises(ConfigError):
        pipe.admit_active_secrets(registry=registry)
    assert pipe.container.active_secrets_admitted is None
    with pytest.raises(RuntimeError):
        pipe.materialize(schema_version=2)
