"""Real public config/provider runs and extension bridge; no production redactor implementation."""

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Literal, Self

import pytest
from config_encoding_fakes import common_document, install_application_encoder
from test_application_settings_connections import prepare as application_fixture
from test_config_decode_connections import make_spec

from backend_logic.runtime.config.contracts import ConfigError, Configuration
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderRecord,
    Secret,
    SecretName,
)
from backend_logic.runtime.config.public.container import Container as ParentContainer
from backend_logic.runtime.config.public.contracts import Output
from backend_logic.runtime.config.public.pipeline import Pipe
from backend_logic.runtime.config.public.provider.container import Container
from backend_logic.runtime.config.public.provider.contracts import PublicProviderDocument
from backend_logic.runtime.config.public.provider.pipeline import Pipe as ProviderPipe
from backend_logic.runtime.config.public.run import run
from backend_logic.storage.files import JsonValue

type Mode = Literal[
    "configured",
    "empty_inactive",
    "model_secret",
    "collision_model",
    "collision_presence",
    "collision_secret",
    "nested_secret",
    "extension_failure",
    "wrong_identity",
    "cross_provider_secret",
    "application_secret",
]


@dataclass
class Extension:
    name: ProviderId
    thinking_enabled: bool
    label: str
    mode: Mode
    calls: list[ProviderId]
    private_value: str = field(repr=False)
    failure: ValueError | None = field(default=None, repr=False)

    def snapshot(self) -> Self:
        return deepcopy(self)

    def encode_fields(self) -> dict[str, JsonValue]:
        self.calls.append(self.name)
        if self.mode == "collision_model":
            return {"model": "overridden"}
        if self.mode == "collision_presence":
            return {"api_key_configured": False}
        if self.mode == "collision_secret":
            return {"api_key": self.private_value}
        if self.mode == "nested_secret":
            return {"provider_extra": [{"text": f"Bearer {self.private_value}"}]}
        if self.mode == "extension_failure":
            self.failure = ValueError(self.private_value)
            raise self.failure
        return {"thinking_enabled": self.thinking_enabled, "fixture_policy": self.label}


@dataclass
class Simulation(Container):
    output_reached: bool = False


class SimulatedProvider(ProviderPipe):
    def __init__(self) -> None:
        self.container: Simulation = Simulation()

    # encode_extension inherits the REAL port handoff and safe exception translation.
    def identify_secrets(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("secret identities require record")
        self.container.secret_names = tuple(self.container.input.secrets)
        return self

    def encode_common(self) -> Self:
        if self.container.input is None or self.container.secret_names is None:
            raise RuntimeError("common wire fixture requires secret identities")
        document = common_document(self.container.input.settings)
        self.container.common = {
            key: value for key, value in document.items() if key not in self.container.secret_names
        }
        return self

    def admit_extension(self) -> Self:
        if (
            self.container.extension is None
            or self.container.input is None
            or self.container.secret_names is None
        ):
            raise RuntimeError("extension fixture requires encoded values and secret identities")
        reserved = {"model", "api_base", "schema_version", "active_provider", "providers"}
        if self.container.common is not None:
            reserved.update(self.container.common)
        reserved.update(self.container.secret_names)
        reserved.update(f"{name}_configured" for name in self.container.secret_names)
        if reserved.intersection(self.container.extension):
            raise ConfigError("unsafe_public_projection", self.container.input.name)
        self.container.extension_admitted = True
        return self

    def encode_presence(self, *, suffix: Literal["_configured"]) -> Self:
        if self.container.input is None or self.container.extension_admitted is not True:
            raise RuntimeError("presence requires admitted extension")
        assert suffix == "_configured"
        self.container.presence = {
            f"{key}{suffix}": bool(secret.value)
            for key, secret in self.container.input.secrets.items()
        }
        return self

    def compose(self) -> Self:
        if (
            self.container.common is None
            or self.container.extension is None
            or self.container.presence is None
        ):
            raise RuntimeError("composition requires all projection slices")
        self.container.document = deepcopy(
            {**self.container.common, **self.container.extension, **self.container.presence}
        )
        return self

    def verify_public(self) -> Self:
        if (
            self.container.document is None
            or self.container.input is None
            or self.container.secret_names is None
        ):
            raise RuntimeError("public fixture verification requires composed document")
        # Deliberately finite ASCII fixtures; repr is NOT a general JSON redactor.
        if set(self.container.secret_names).intersection(self.container.document) or any(
            secret.value and secret.value in repr(self.container.document)
            for secret in self.container.input.secrets.values()
        ):
            raise ConfigError("unsafe_public_projection", self.container.input.name)
        self.container.public_admitted = True
        return self

    def materialize(self) -> PublicProviderDocument:
        assert self.container.public_admitted is True
        if self.container.document is None:
            raise RuntimeError("public output requires completed document")
        self.container.output_reached = True
        return PublicProviderDocument(self.container.document)


@dataclass
class ParentSimulation(ParentContainer):
    output_reached: bool = False


class SimulatedPublic(Pipe):
    def __init__(self) -> None:
        self.container: ParentSimulation = ParentSimulation()

    # Both application and provider children inherit the REAL handoffs.

    def compose(self) -> Self:
        if self.container.input is None or self.container.application is None:
            raise RuntimeError("public config fixture requires input/application")
        assert set(self.container.providers) == set(self.container.input.providers)
        assert self.container.input.active_provider in self.container.providers
        self.container.document = {
            **self.container.application,
            "schema_version": self.container.input.schema_version,
            "active_provider": self.container.input.active_provider,
            "providers": self.container.providers,
        }
        return self

    def verify_public(self) -> Self:
        if self.container.document is None or self.container.input is None:
            raise RuntimeError("whole-view verification requires a composed document")
        # Finite ASCII fixtures only; production recursive validation remains a stub.
        if any(
            secret.value and secret.value in repr(self.container.document)
            for provider in self.container.input.providers.values()
            for secret in provider.secrets.values()
        ):
            raise ConfigError("unsafe_public_projection")
        self.container.public_admitted = True
        return self

    def materialize(self) -> Output:
        if self.container.document is None or self.container.public_admitted is not True:
            raise RuntimeError("public output requires global privacy admission")
        self.container.output_reached = True
        return self.container.document


@pytest.mark.parametrize(
    "mode",
    [
        "configured",
        "empty_inactive",
        "model_secret",
        "collision_model",
        "collision_presence",
        "collision_secret",
        "nested_secret",
        "extension_failure",
        "wrong_identity",
        "cross_provider_secret",
        "application_secret",
    ],
)
def test_public_config_runs_exclude_secrets_and_preserve_declared_wire_fields(
    mode: Mode, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[ProviderId] = []
    cloud_id, oauth_id = ProviderId("cloud-fixture"), ProviderId("addon.oauth")
    cloud = make_spec(cloud_id, cloud=True, number=1, events=[])
    oauth = make_spec(oauth_id, cloud=False, number=2, events=[])
    private_value = "" if mode == "empty_inactive" else "SYNTHETIC_PRIVATE_KEY"
    extension = Extension(cloud_id, True, "cloud-policy", mode, calls, private_value)
    cloud_record = ProviderRecord(
        cloud_id, cloud.common, {SecretName("api_key"): Secret(private_value)}, extension
    )
    oauth_record = ProviderRecord(
        oauth_id,
        oauth.common,
        {},
        Extension(oauth_id, False, "oauth-policy", "configured", calls, ""),
    )
    if mode == "cross_provider_secret":
        oauth_record.extension = Extension(
            oauth_id, False, "oauth-policy", "nested_secret", calls, private_value
        )
    if mode == "model_secret":
        cloud_record.settings.model = "SYNTHETIC_PRIVATE_MODEL"
        cloud_record.secrets[SecretName("model")] = Secret(cloud_record.settings.model)
    if mode == "wrong_identity":
        cloud_record.name = ProviderId("another-provider")
    configuration = Configuration(
        2,
        application_fixture("configured").expected,
        oauth_id if mode == "empty_inactive" else cloud_id,
        {cloud_id: cloud_record, oauth_id: oauth_record},
    )
    before_application = deepcopy(configuration.application)
    if mode == "application_secret":
        configuration.application.language = private_value
        before_application.language = private_value
    before_settings = [deepcopy(record.settings) for record in configuration.providers.values()]
    before_secrets = [deepcopy(record.secrets) for record in configuration.providers.values()]
    parent = SimulatedPublic()
    children: list[SimulatedProvider] = []

    def factory(initial: Configuration) -> Pipe:
        parent.container.input = initial
        return parent

    def child_factory(initial: ProviderRecord) -> ProviderPipe:
        pipe = SimulatedProvider()
        pipe.container.input = initial
        children.append(pipe)
        return pipe

    monkeypatch.setattr(Pipe, "get", staticmethod(factory))
    monkeypatch.setattr(ProviderPipe, "get", staticmethod(child_factory))
    install_application_encoder(monkeypatch)
    if mode in {"configured", "empty_inactive", "model_secret"}:
        result = run(configuration)
        assert (
            result["schema_version"] == 2
            and result["active_provider"] == configuration.active_provider
        )
        assert result["language"] == "English"
        assert result["auto_event_enabled"] is False
        assert result["character_roteiro_alignment_enabled"] is True
        assert result["automatic_compaction_threshold_percent"] == 77
        visible = result["providers"][cloud_id]
        assert "api_key" not in visible
        assert visible["api_key_configured"] == (mode != "empty_inactive")
        assert visible["fixture_policy"] == "cloud-policy"
        assert visible["context_max"] == cloud.common.context_max
        assert "api_key_configured" not in result["providers"][oauth_id]
        assert result["providers"][oauth_id]["model"] == ""
        assert result["providers"][oauth_id]["fixture_policy"] == "oauth-policy"
        assert "SYNTHETIC_PRIVATE" not in repr(result)
        if mode == "model_secret":
            assert "model" not in visible and visible["model_configured"] is True
        else:
            assert visible["model"] == "fixture-model"
        assert calls == [cloud_id, oauth_id]
        assert len(children) == 2 and all(child.container.output_reached for child in children)
        # The output is detached: a UI-side consumer cannot mutate canonical application/settings.
        result["language"] = "changed outside canonical state"
        visible["model"] = "changed outside canonical state"
    else:
        with pytest.raises(ConfigError) as error:
            run(configuration)
        assert error.value.code == (
            "invalid_provider" if mode == "wrong_identity" else "unsafe_public_projection"
        )
        assert "SYNTHETIC_PRIVATE" not in str(error.value)
        assert not parent.container.output_reached
        if mode == "wrong_identity":
            assert children == [] and calls == []
        elif mode in {"cross_provider_secret", "application_secret"}:
            assert calls == [cloud_id, oauth_id]
            assert len(children) == 2 and all(child.container.output_reached for child in children)
            assert parent.container.public_admitted is None
        else:
            assert calls == [cloud_id]
            assert len(children) == 1 and not children[0].container.output_reached
        if mode == "extension_failure":
            assert error.value.__cause__ is extension.failure
    assert configuration.application == before_application
    assert [record.settings for record in configuration.providers.values()] == before_settings
    assert [record.secrets for record in configuration.providers.values()] == before_secrets
