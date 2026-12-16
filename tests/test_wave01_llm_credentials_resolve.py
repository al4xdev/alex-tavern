"""Real credential pipeline with typed, offline provider-boundary fixtures."""

from asyncio import CancelledError
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Self

import httpx
import pytest

from backend_logic.llm.credentials.contracts import (
    CredentialRejectedError,
    Credentials,
    ResolutionError,
)
from backend_logic.llm.credentials.resolve.pipeline import Pipe
from backend_logic.llm.credentials.resolve.run import run
from backend_logic.llm.target.contracts import (
    ApiBase,
    EffectiveTarget,
    ModelName,
    TargetConfiguration,
    TargetError,
)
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
    thinking_enabled: bool = True

    def snapshot(self) -> Self:
        return deepcopy(self)

    def encode_fields(self) -> dict[str, JsonValue]:
        return {"thinking_enabled": self.thinking_enabled}


def target() -> TargetConfiguration:
    return TargetConfiguration(
        target=EffectiveTarget(
            ProviderId("fixture"), ModelName("effective-model"), ApiBase(""), False
        ),
        application=ApplicationSettings(
            "Portuguese",
            CompactionPolicy(RecentTurnCount(200), False, ThresholdPercent(80)),
            AutoEventPolicy(True, Probability(0.05), Probability(0.12), Probability(0.85)),
            AutonomousBeatLimit(6),
            StoryDirection(False, False),
        ),
        settings=ProviderSettings(
            "",
            "effective-model",
            TokenCount(8192),
            TokenCount(1024),
            TokenCount(512),
            WordCount(100),
            SentenceCount(3),
            TokenCount(1024),
            TimeoutSeconds(60.0),
        ),
        secrets={SecretName("api_key"): Secret("synthetic-config-key")},
        configured_extension=Extension(),
    )


@dataclass
class Call:
    initial: TargetConfiguration
    client: httpx.AsyncClient
    rejected: Credentials | None


@dataclass
class Resolver:
    material: Credentials
    failure: BaseException | None = None
    name: ProviderId = ProviderId("fixture")
    calls: list[Call] = field(default_factory=list)

    async def resolve(
        self,
        initial: TargetConfiguration,
        *,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Credentials:
        self.calls.append(Call(initial, client, rejected))
        if self.failure is not None:
            raise self.failure
        return self.material


def no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError("Credential pipeline tests must not dispatch HTTP")


async def test_real_run_preserves_material_and_explicit_refresh_handoff() -> None:
    initial = target()
    original = deepcopy(initial)
    previous = Credentials({"Authorization": "Bearer synthetic-old"}, ("synthetic-old",), True)
    material = Credentials(
        {"Authorization": "Bearer synthetic-new", "X-Provider": "fixture"},
        ("synthetic-new", "synthetic-refresh"),
        True,
    )
    resolver = Resolver(material)
    async with httpx.AsyncClient(transport=httpx.MockTransport(no_network)) as client:
        result = await run(initial, resolver=resolver, client=client, rejected=previous)
        assert result is material
        assert len(resolver.calls) == 1
        call = resolver.calls[0]
        assert call.initial is initial
        assert call.client is client
        assert call.rejected is previous
        assert call.initial.target.thinking_enabled is False
        assert call.initial.configured_extension.thinking_enabled is True
        assert not client.is_closed
    assert initial == original
    assert previous.headers == {"Authorization": "Bearer synthetic-old"}


async def test_empty_material_is_success_and_terminal_does_not_resolve_again() -> None:
    material = Credentials({}, (), False)
    resolver = Resolver(material)
    pipe = Pipe.get(target())
    async with httpx.AsyncClient(transport=httpx.MockTransport(no_network)) as client:
        assert await pipe.resolve_once(resolver=resolver, client=client, rejected=None) is pipe
        assert pipe.materialize() is material
        assert pipe.materialize() is material
        assert len(resolver.calls) == 1
        assert resolver.calls[0].rejected is None
        assert await run(target(), resolver=resolver, client=client, rejected=None) is material
        assert len(resolver.calls) == 2


def test_unfinished_terminal_fails_without_fabricating_credentials() -> None:
    for pipe in (Pipe(), Pipe.get(target())):
        with pytest.raises(RuntimeError, match="requires completed material"):
            pipe.materialize()
        assert pipe.container.credentials is None


async def test_missing_target_and_provider_mismatch_never_call_resolver() -> None:
    resolver = Resolver(Credentials({}, (), False), name=ProviderId("different-provider"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(no_network)) as client:
        with pytest.raises(RuntimeError, match="requires effective target"):
            await Pipe().resolve_once(resolver=resolver, client=client, rejected=None)
        with pytest.raises(TargetError, match="provider_mismatch"):
            await run(target(), resolver=resolver, client=client, rejected=None)
    assert resolver.calls == []


async def test_prerequisite_rejection_preserves_exact_material_without_retry() -> None:
    material = Credentials(
        {"Authorization": "Bearer synthetic-rejected"}, ("synthetic-rejected",), True
    )
    rejection = CredentialRejectedError(material)
    resolver = Resolver(material, failure=rejection)
    async with httpx.AsyncClient(transport=httpx.MockTransport(no_network)) as client:
        with pytest.raises(CredentialRejectedError) as caught:
            await run(target(), resolver=resolver, client=client, rejected=None)
    assert caught.value is rejection
    assert caught.value.credentials is material
    assert len(resolver.calls) == 1


async def test_provider_failure_exposes_fixed_message_and_no_partial_result() -> None:
    failure = ValueError("synthetic-private-token")
    resolver = Resolver(Credentials({}, (), False), failure=failure)
    pipe = Pipe.get(target())
    async with httpx.AsyncClient(transport=httpx.MockTransport(no_network)) as client:
        with pytest.raises(ResolutionError) as caught:
            await pipe.resolve_once(resolver=resolver, client=client, rejected=None)
    assert str(caught.value) == "Provider credential resolution failed"
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True
    # Suppressed traceback context remains private; it is not a diagnostic redactor.
    assert caught.value.__context__ is failure
    assert len(resolver.calls) == 1
    with pytest.raises(RuntimeError, match="requires completed material"):
        pipe.materialize()


async def test_cancellation_propagates_without_retry_or_material() -> None:
    cancellation = CancelledError()
    resolver = Resolver(Credentials({}, (), False), failure=cancellation)
    pipe = Pipe.get(target())
    async with httpx.AsyncClient(transport=httpx.MockTransport(no_network)) as client:
        with pytest.raises(CancelledError) as caught:
            await pipe.resolve_once(resolver=resolver, client=client, rejected=None)
    assert caught.value is cancellation
    assert len(resolver.calls) == 1
    assert pipe.container.credentials is None
    with pytest.raises(RuntimeError, match="requires completed material"):
        pipe.materialize()
