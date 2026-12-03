"""Three real runs and real adapter bridges; finite typed fixtures, not a config implementation."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Literal, Self

import pytest
from test_application_settings_connections import SimulatedApplication
from test_application_settings_connections import (
    prepare as prepare_application,
)

from backend_logic.runtime.config.application.pipeline import Pipe as ApplicationPipe
from backend_logic.runtime.config.contracts import ConfigError, Configuration
from backend_logic.runtime.config.decode.pipeline import Pipe
from backend_logic.runtime.config.decode.run import run
from backend_logic.runtime.config.providers.admit.container import Container as ProviderContainer
from backend_logic.runtime.config.providers.admit.contracts import Input
from backend_logic.runtime.config.providers.admit.pipeline import Pipe as ProviderPipe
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

type Case = Literal[
    "configured",
    "oauth_disconnected",
    "inactive_endpoint",
    "active_secret",
    "extension",
    "extension_collision",
    "invalid_secret",
    "null_provider",
    "unknown_active",
    "duplicate_registry",
    "wrong_record_identity",
]


@dataclass
class Extension:
    thinking_enabled: bool
    policy_label: str

    def snapshot(self) -> Self:
        return deepcopy(self)

    def encode_fields(self) -> dict[str, JsonValue]:
        return {"thinking_enabled": self.thinking_enabled, "fixture_policy": self.policy_label}


@dataclass
class CollidingExtension(Extension):
    def encode_fields(self) -> dict[str, JsonValue]:
        return {"model": "not-the-admitted-model"}


@dataclass
class Spec:
    name: ProviderId
    model_required: bool
    secret_fields: tuple[SecretName, ...]
    requires_secret_when_active: bool
    common: ProviderSettings
    document: dict[str, JsonValue]
    extension: Extension
    events: list[str]
    reject_endpoint: bool = False

    def default_document(self) -> JsonValue:
        self.events.append(f"defaults:{self.name}")
        return deepcopy(self.document)

    def validate_endpoint(self, api_base: str) -> None:
        self.events.append(f"endpoint:{self.name}")
        assert api_base == self.common.api_base
        if self.reject_endpoint:
            raise ValueError("synthetic private endpoint diagnostic")

    def admit_extension(
        self, document: Mapping[str, JsonValue], *, common: ProviderSettings
    ) -> ProviderExtension:
        self.events.append(f"extension:{self.name}")
        assert common == self.common
        assert document["fixture_policy"] == self.extension.policy_label
        if document["thinking_enabled"] != self.extension.thinking_enabled:
            raise ConfigError("invalid_extension", self.name)
        return deepcopy(self.extension)


@dataclass
class Harness:
    case: Case
    specs: dict[ProviderId, Spec]
    events: list[str]
    inputs: list[Input] = field(default_factory=list)


@dataclass
class ProviderSimulation(ProviderContainer):
    harness: Harness | None = None


class SimulatedProvider(ProviderPipe):
    def __init__(self) -> None:
        self.container: ProviderSimulation = ProviderSimulation()

    # validate_endpoint/admit_extension inherit the REAL adapter resource handoffs.
    def require_object(self, *, spec: ProviderSpec) -> Self:
        initial = self.container.input
        harness = self.container.harness
        if initial is None or harness is None or initial.name != spec.name:
            raise AssertionError("provider child identity/resource mismatch")
        harness.inputs.append(deepcopy(initial))
        if not isinstance(initial.document, dict):
            raise ConfigError("invalid_provider", initial.name)
        assert initial.document == harness.specs[initial.name].document
        self.container.document = deepcopy(initial.document)
        return self

    def read_common(self, *, model_required: bool) -> Self:
        if (
            self.container.input is None
            or self.container.harness is None
            or self.container.document is None
        ):
            raise RuntimeError("common fixture requires admitted object")
        spec = self.container.harness.specs[self.container.input.name]
        assert model_required == spec.model_required
        self.container.settings = deepcopy(spec.common)
        return self

    def confirm_extension(self, *, secret_fields: tuple[SecretName, ...]) -> Self:
        if self.container.extension is None or self.container.settings is None:
            raise RuntimeError("extension confirmation requires completed adapter result")
        if self.container.input is None:
            raise RuntimeError("extension fixture requires provider identity")
        keys = self.container.extension.encode_fields()
        if set(secret_fields).intersection(keys) or "model" in keys:
            raise ConfigError("invalid_extension", self.container.input.name)
        self.container.extension_admitted = True
        return self

    def read_secrets(self, *, fields: tuple[SecretName, ...]) -> Self:
        if (
            self.container.document is None
            or self.container.harness is None
            or self.container.input is None
        ):
            raise RuntimeError("secrets fixture requires admitted provider input")
        assert (
            self.container.endpoint_admitted is True and self.container.extension_admitted is True
        )
        self.container.harness.events.append(f"secrets:{self.container.input.name}")
        secrets: dict[SecretName, Secret] = {}
        for name in fields:
            value = self.container.document.get(name, "")
            if not isinstance(value, str):
                raise ConfigError("invalid_secret", self.container.input.name)
            secrets[name] = Secret(value.strip())
        self.container.secrets = secrets
        return self

    def materialize(self) -> ProviderRecord:
        if (
            self.container.input is None
            or self.container.settings is None
            or self.container.secrets is None
        ):
            raise RuntimeError("provider output requires common fields/secrets")
        if self.container.extension is None or self.container.harness is None:
            raise RuntimeError("provider output requires extension")
        name = self.container.input.name
        if self.container.harness.case == "wrong_record_identity":
            name = ProviderId("not-the-requested-provider")
        return ProviderRecord(
            name, self.container.settings, self.container.secrets, self.container.extension
        )


class SimulatedDecode(Pipe):
    def require_object(self) -> Self:
        if not isinstance(self.container.input, dict):
            raise ConfigError("invalid_document")
        self.container.document = deepcopy(self.container.input)
        return self

    # Application and per-provider child integrations inherit REAL methods.
    def resolve_registry(self, *, registry: Registry) -> Self:
        if self.container.document is None or self.container.application is None:
            raise RuntimeError("registry fixture requires application admission")
        names = [spec.name for spec in registry.entries]
        if len(set(names)) != len(names) or any(not name for name in names):
            raise ConfigError("invalid_registry")
        active = self.container.document["active_provider"]
        if not isinstance(active, str) or active not in names:
            raise ConfigError("unknown_provider")
        providers = self.container.document["providers"]
        if not isinstance(providers, dict):
            raise ConfigError("invalid_document")
        self.container.provider_documents = providers
        self.container.active_provider = next(name for name in names if name == active)
        return self

    def admit_active_secrets(self, *, registry: Registry) -> Self:
        if self.container.active_provider is None:
            raise RuntimeError("active admission requires selected identity")
        assert set(self.container.providers) == {spec.name for spec in registry.entries}
        spec = next(
            spec for spec in registry.entries if spec.name == self.container.active_provider
        )
        record = self.container.providers[spec.name]
        if spec.requires_secret_when_active and any(
            not record.secrets[key].value for key in spec.secret_fields
        ):
            raise ConfigError("active_secret_required", spec.name)
        self.container.active_secrets_admitted = True
        return self

    def materialize(self, *, schema_version: Literal[2]) -> Configuration:
        if self.container.application is None or self.container.active_provider is None:
            raise RuntimeError("config output requires application/selection")
        assert self.container.active_secrets_admitted is True
        return Configuration(
            schema_version,
            self.container.application,
            self.container.active_provider,
            self.container.providers,
        )


def make_spec(name: ProviderId, *, cloud: bool, number: int, events: list[str]) -> Spec:
    common = ProviderSettings(
        f"https://{name}.example",
        "fixture-model" if cloud else "",
        TokenCount(4096 + number),
        TokenCount(1000 + number),
        TokenCount(200 + number),
        WordCount(150 + number),
        SentenceCount(3 + number),
        TokenCount(300 + number),
        TimeoutSeconds(60.0 + number),
    )
    document: dict[str, JsonValue] = {
        "api_base": common.api_base,
        "model": common.model,
        "context_max": common.context_max,
        "max_tokens_narrator": common.max_tokens_narrator,
        "max_tokens_character": common.max_tokens_character,
        "narrator_min_words": common.narrator_min_words,
        "character_max_sentences": common.character_max_sentences,
        "summarizer_max_tokens": common.summarizer_max_tokens,
        "llm_timeout_seconds": common.llm_timeout_seconds,
        "thinking_enabled": cloud,
        "fixture_policy": f"policy-{number}",
    }
    if cloud:
        document["api_key"] = "  synthetic-not-an-account  "
    return Spec(
        name,
        cloud,
        (SecretName("api_key"),) if cloud else (),
        cloud,
        common,
        document,
        Extension(cloud, f"policy-{number}"),
        events,
    )


@pytest.mark.parametrize(
    "case",
    [
        "configured",
        "oauth_disconnected",
        "inactive_endpoint",
        "active_secret",
        "extension",
        "extension_collision",
        "invalid_secret",
        "null_provider",
        "unknown_active",
        "duplicate_registry",
        "wrong_record_identity",
    ],
)
def test_complete_decode_connects_dynamic_registry_application_and_provider_runs(
    case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    cloud = make_spec(ProviderId("cloud-fixture"), cloud=True, number=1, events=events)
    oauth = make_spec(ProviderId("addon.oauth"), cloud=False, number=2, events=events)
    local = make_spec(ProviderId("local-fixture"), cloud=False, number=3, events=events)
    if case in {"oauth_disconnected", "inactive_endpoint", "active_secret"}:
        cloud.document["api_key"] = ""
    if case == "inactive_endpoint":
        cloud.reject_endpoint = True
    if case == "extension":
        cloud.document["thinking_enabled"] = False
    if case == "extension_collision":
        cloud.extension = CollidingExtension(True, cloud.extension.policy_label)
    if case == "invalid_secret":
        cloud.document["api_key"] = 42
    specs = {spec.name: spec for spec in (cloud, oauth, local)}
    harness = Harness(case, specs, events)
    registry = Registry((cloud, oauth, local) if case != "duplicate_registry" else (cloud, cloud))
    application = prepare_application("configured")
    document = application.document
    assert isinstance(document, dict)
    document["active_provider"] = (
        oauth.name if case in {"oauth_disconnected", "inactive_endpoint"} else cloud.name
    )
    if case == "unknown_active":
        document["active_provider"] = "unregistered"
    document["providers"] = {
        cloud.name: None if case == "null_provider" else deepcopy(cloud.document),
        oauth.name: deepcopy(oauth.document),
        "unused-unregistered": {"discarded": True},
    }
    before = deepcopy(document)
    common_before = [deepcopy(spec.common) for spec in (cloud, oauth, local)]
    parent = SimulatedDecode()
    app_pipe = SimulatedApplication()
    app_pipe.container.fixture = application

    def parent_factory(initial: JsonValue) -> Pipe:
        parent.container.input = initial
        return parent

    def application_factory(initial: JsonValue) -> ApplicationPipe:
        app_pipe.container.input = initial
        return app_pipe

    def provider_factory(initial: Input) -> ProviderPipe:
        pipe = SimulatedProvider()
        pipe.container.input = initial
        pipe.container.harness = harness
        return pipe

    monkeypatch.setattr(Pipe, "get", staticmethod(parent_factory))
    monkeypatch.setattr(ApplicationPipe, "get", staticmethod(application_factory))
    monkeypatch.setattr(ProviderPipe, "get", staticmethod(provider_factory))
    if case in {"configured", "oauth_disconnected"}:
        result = run(document, registry=registry)
        assert result.application == application.expected
        assert result.active_provider == (cloud.name if case == "configured" else oauth.name)
        assert set(result.providers) == set(specs)
        for name, record in result.providers.items():
            assert record.name == name
            assert record.settings == specs[name].common
            assert record.extension.encode_fields() == specs[name].extension.encode_fields()
        assert result.providers[oauth.name].settings.model == ""
        assert result.providers[oauth.name].secrets == {}
        expected_secret = "synthetic-not-an-account" if case == "configured" else ""
        assert result.providers[cloud.name].secrets[SecretName("api_key")].value == expected_secret
        assert "synthetic-not-an-account" not in repr(result)
        assert events == [
            "endpoint:cloud-fixture",
            "extension:cloud-fixture",
            "secrets:cloud-fixture",
            "endpoint:addon.oauth",
            "extension:addon.oauth",
            "secrets:addon.oauth",
            "defaults:local-fixture",
            "endpoint:local-fixture",
            "extension:local-fixture",
            "secrets:local-fixture",
        ]
        assert [value.name for value in harness.inputs] == [cloud.name, oauth.name, local.name]
    else:
        with pytest.raises(ConfigError) as failure:
            run(document, registry=registry)
        assert (
            failure.value.code
            == {
                "inactive_endpoint": "endpoint_rejected",
                "active_secret": "active_secret_required",
                "extension": "invalid_extension",
                "extension_collision": "invalid_extension",
                "invalid_secret": "invalid_secret",
                "null_provider": "invalid_provider",
                "unknown_active": "unknown_provider",
                "duplicate_registry": "invalid_registry",
                "wrong_record_identity": "invalid_provider",
            }[case]
        )
        assert parent.container.active_secrets_admitted is None
        if case in {"unknown_active", "duplicate_registry"}:
            assert harness.inputs == [] and events == []
        elif case == "null_provider":
            assert len(harness.inputs) == 1 and events == []
        elif case in {"inactive_endpoint", "extension", "extension_collision"}:
            assert "secrets:cloud-fixture" not in events
            assert len(harness.inputs) == 1
        elif case == "wrong_record_identity":
            assert parent.container.providers == {}
        elif case == "invalid_secret":
            assert len(harness.inputs) == 1
            assert events[-1] == "secrets:cloud-fixture"
        else:
            assert len(harness.inputs) == 3
    assert document == before
    assert [spec.common for spec in (cloud, oauth, local)] == common_before
