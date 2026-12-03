"""Effective-target handoff to one credential attempt; no generation or live auth."""

from asyncio import CancelledError
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal, Self

import httpx
import pytest
from test_application_settings_connections import prepare
from test_config_active_connections import Extension, SimulatedRequest, SimulatedSnapshot
from test_config_decode_connections import make_spec

from backend_logic.llm.credentials.contracts import (
    CredentialRejectedError,
    Credentials,
    ResolutionError,
)
from backend_logic.llm.credentials.resolve.container import Container as CredentialContainer
from backend_logic.llm.credentials.resolve.pipeline import Pipe as CredentialPipe
from backend_logic.llm.credentials.resolve.run import run as resolve
from backend_logic.llm.target.container import Container
from backend_logic.llm.target.contracts import (
    ApiBase,
    EffectiveTarget,
    Input,
    ModelName,
    TargetConfiguration,
    TargetError,
)
from backend_logic.llm.target.pipeline import Pipe
from backend_logic.llm.target.run import run
from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.active.request.contracts import RequestDefaults
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderRecord,
    Secret,
    SecretName,
)

type Case = Literal[
    "override",
    "empty_model",
    "endpoint_refused",
    "policy_mismatch",
    "resolver_mismatch",
    "auth_rejected",
    "auth_error",
    "cancelled",
    "refresh",
    "terminal_failure",
    "target_inconsistent",
]


@dataclass
class Simulation(Container):
    inconsistent: bool = False


class SimulatedTarget(Pipe):
    def __init__(self) -> None:
        self.container: Simulation = Simulation()

    # Snapshot and endpoint-policy handoffs inherit actual implementations.
    def bind_effective_target(self) -> Self:
        initial, copied = self.container.input, self.container.snapshot
        assert initial is not None and copied is not None
        assert self.container.endpoint_admitted is True
        copied.provider.settings.model = initial.model
        copied.provider.settings.api_base = initial.api_base
        self.container.bound = TargetConfiguration(
            EffectiveTarget(
                copied.provider.name, initial.model, initial.api_base, initial.thinking_enabled
            ),
            copied.application,
            copied.provider.settings,
            copied.provider.secrets,
            copied.provider.extension,
        )
        if self.container.inconsistent:
            copied.provider.settings.model = "stale-configured-model"
        return self

    def materialize(self) -> TargetConfiguration:
        bound = self.container.bound
        assert bound is not None and self.container.endpoint_admitted is True
        if (
            bound.settings.model != bound.target.model
            or bound.settings.api_base != bound.target.api_base
        ):
            raise TargetError("inconsistent_target")
        return bound


@dataclass
class CredentialSimulation(CredentialContainer):
    fail_result: bool = False


class SimulatedCredentials(CredentialPipe):
    def __init__(self) -> None:
        self.container: CredentialSimulation = CredentialSimulation()

    def materialize(self) -> Credentials:
        assert self.container.credentials is not None
        if self.container.fail_result:
            raise RuntimeError("synthetic credential result failure")
        return self.container.credentials


@dataclass
class Policy:
    name: ProviderId
    seen: list[str]

    def validate_endpoint(self, api_base: str) -> None:
        self.seen.append(api_base)
        if api_base != "https://effective.example":
            raise ValueError("synthetic private endpoint diagnostic")


@dataclass
class Resolver:
    name: ProviderId
    case: Case
    material: Credentials
    rejection: CredentialRejectedError
    expected_rejected: Credentials | None
    seen: list[TargetConfiguration]

    async def resolve(
        self,
        initial: TargetConfiguration,
        *,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Credentials:
        assert not client.is_closed and rejected is self.expected_rejected
        assert initial.target.model == ("" if self.case == "empty_model" else "effective-model")
        assert initial.target.api_base == initial.settings.api_base == "https://effective.example"
        assert initial.settings.model == initial.target.model
        assert initial.target.thinking_enabled is False
        assert initial.configured_extension.thinking_enabled is True
        assert initial.secrets[SecretName("api_key")].value == "fixture-private-api"
        self.seen.append(deepcopy(initial))
        if self.case == "auth_rejected":
            raise self.rejection
        if self.case == "auth_error":
            raise ValueError("fixture-private-grant")
        if self.case == "cancelled":
            raise CancelledError()
        return self.material


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "override",
        "empty_model",
        "endpoint_refused",
        "policy_mismatch",
        "resolver_mismatch",
        "auth_rejected",
        "auth_error",
        "cancelled",
        "refresh",
        "terminal_failure",
        "target_inconsistent",
    ],
)
async def test_effective_target_precedes_private_resolution_and_never_dispatches(
    case: Case,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = make_spec(ProviderId("fixture-provider"), cloud=True, number=3, events=[])
    defaults = RequestDefaults(
        ActiveConfiguration(
            prepare("configured").expected,
            ProviderRecord(
                spec.name,
                deepcopy(spec.common),
                {SecretName("api_key"): Secret("fixture-private-api")},
                Extension(True, "typed-extension", [3, 9]),
            ),
        )
    )
    original = deepcopy(defaults)
    initial = Input(
        defaults,
        ModelName("" if case == "empty_model" else "effective-model"),
        ApiBase(
            "https://refused.example" if case == "endpoint_refused" else "https://effective.example"
        ),
        False,
    )
    policy = Policy(ProviderId("other") if case == "policy_mismatch" else spec.name, [])
    material = Credentials(
        {"Authorization": "Bearer fixture-private-grant"}, ("fixture-private-grant",), True
    )
    previous = (
        Credentials({"Authorization": "Bearer fixture-old-grant"}, ("fixture-old-grant",), True)
        if case == "refresh"
        else None
    )
    resolver = Resolver(
        ProviderId("other") if case == "resolver_mismatch" else spec.name,
        case,
        material,
        CredentialRejectedError(material),
        previous,
        [],
    )
    target_pipe, credentials_pipe = SimulatedTarget(), SimulatedCredentials()
    target_pipe.container.inconsistent = case == "target_inconsistent"
    credentials_pipe.container.fail_result = case == "terminal_failure"

    def target_factory(value: Input) -> Pipe:
        target_pipe.container.input = value
        return target_pipe

    def credentials_factory(value: TargetConfiguration) -> CredentialPipe:
        credentials_pipe.container.input = value
        return credentials_pipe

    def no_network(request: httpx.Request) -> httpx.Response:
        raise AssertionError(
            "neither generation nor prerequisite HTTP is authorized in this rehearsal"
        )

    from backend_logic.runtime.config.active.request import run as request_module
    from backend_logic.runtime.config.active.snapshot import run as snapshot_module

    monkeypatch.setattr(request_module, "Pipe", SimulatedRequest)
    monkeypatch.setattr(snapshot_module, "Pipe", SimulatedSnapshot)
    monkeypatch.setattr(Pipe, "get", staticmethod(target_factory))
    monkeypatch.setattr(CredentialPipe, "get", staticmethod(credentials_factory))
    if case in {"endpoint_refused", "policy_mismatch", "target_inconsistent"}:
        with pytest.raises(TargetError) as target_failure:
            run(initial, policy=policy)
        assert (
            target_failure.value.code
            == {
                "endpoint_refused": "endpoint_rejected",
                "policy_mismatch": "provider_mismatch",
                "target_inconsistent": "inconsistent_target",
            }[case]
        )
        assert not resolver.seen
    else:
        target = run(initial, policy=policy)
        assert target.application == defaults.application
        assert target.settings.context_max == defaults.provider.settings.context_max
        assert target.settings.max_tokens_narrator == defaults.provider.settings.max_tokens_narrator
        assert target.settings is not defaults.provider.settings
        assert target.secrets is not defaults.provider.secrets
        assert target.configured_extension is not defaults.provider.extension
        async with httpx.AsyncClient(transport=httpx.MockTransport(no_network)) as client:
            if case == "resolver_mismatch":
                with pytest.raises(TargetError, match="provider_mismatch"):
                    await resolve(target, resolver=resolver, client=client, rejected=previous)
                assert not resolver.seen
            elif case == "auth_rejected":
                with pytest.raises(CredentialRejectedError) as rejected_failure:
                    await resolve(target, resolver=resolver, client=client, rejected=previous)
                assert rejected_failure.value is resolver.rejection
                assert rejected_failure.value.credentials is material
            elif case == "auth_error":
                with pytest.raises(ResolutionError) as resolution_failure:
                    await resolve(target, resolver=resolver, client=client, rejected=previous)
                assert "fixture-private-grant" not in str(resolution_failure.value)
                assert resolution_failure.value.__cause__ is None
                assert resolution_failure.value.__suppress_context__ is True
            elif case == "cancelled":
                with pytest.raises(CancelledError):
                    await resolve(target, resolver=resolver, client=client, rejected=previous)
            elif case == "terminal_failure":
                with pytest.raises(RuntimeError, match="credential result failure"):
                    await resolve(target, resolver=resolver, client=client, rejected=previous)
                assert credentials_pipe.container.credentials is material
            else:
                assert (
                    await resolve(target, resolver=resolver, client=client, rejected=previous)
                    is material
                )
        assert len(resolver.seen) == (0 if case == "resolver_mismatch" else 1)
    assert defaults == original
    assert not spec.events
    assert policy.seen == ([] if case == "policy_mismatch" else [initial.api_base])
    assert "fixture-private-grant" not in repr(material)
