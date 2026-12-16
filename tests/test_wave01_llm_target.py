"""Production target binding with a typed snapshot child; no provider or filesystem I/O."""

from asyncio import CancelledError
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal, Self

import pytest

from backend_logic.llm.target.contracts import ApiBase, Input, ModelName, TargetError
from backend_logic.llm.target.pipeline import Pipe
from backend_logic.llm.target.run import run
from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.active.request import run as copying
from backend_logic.runtime.config.active.request.contracts import RequestDefaults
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
    labels: list[str]

    def snapshot(self) -> Self:
        return deepcopy(self)

    def encode_fields(self) -> dict[str, JsonValue]:
        raise AssertionError("target must not serialize private configuration")


@dataclass
class Policy:
    name: ProviderId
    seen: list[str]
    failure: Exception | CancelledError | None = None

    def validate_endpoint(self, api_base: str) -> None:
        self.seen.append(api_base)
        if self.failure is not None:
            raise self.failure


def initial() -> Input:
    return Input(
        RequestDefaults(
            ActiveConfiguration(
                ApplicationSettings(
                    "Portuguese",
                    CompactionPolicy(RecentTurnCount(40), True, ThresholdPercent(75)),
                    AutoEventPolicy(True, Probability(0.1), Probability(0.2), Probability(0.7)),
                    AutonomousBeatLimit(5),
                    StoryDirection(True, False),
                ),
                ProviderRecord(
                    ProviderId("fixture-local"),
                    ProviderSettings(
                        "http://configured.local/v1",
                        "configured-model",
                        TokenCount(12000),
                        TokenCount(900),
                        TokenCount(400),
                        WordCount(70),
                        SentenceCount(4),
                        TokenCount(600),
                        TimeoutSeconds(32.5),
                    ),
                    {SecretName("api_key"): Secret("synthetic-private-key")},
                    Extension(True, ["preserve", "configured"]),
                ),
            )
        ),
        ModelName("effective-model"),
        ApiBase("http://effective.local/v1"),
        False,
    )


def install_snapshot(monkeypatch: pytest.MonkeyPatch) -> list[ActiveConfiguration]:
    seen: list[ActiveConfiguration] = []

    def snapshot(value: ActiveConfiguration) -> RequestDefaults:
        seen.append(value)
        return RequestDefaults(deepcopy(value))

    # The child is outside this worker's ownership; all target methods stay real.
    monkeypatch.setattr(copying, "run", snapshot)
    return seen


def test_run_binds_overrides_and_preserves_private_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = install_snapshot(monkeypatch)
    request = initial()
    original = deepcopy(request)
    policy = Policy(request.defaults.provider.name, [])

    result = run(request, policy=policy)

    assert seen == [request.defaults]
    assert seen[0] is request.defaults
    assert policy.seen == [request.api_base]
    assert result.target.provider == request.defaults.provider.name
    assert result.target.model == result.settings.model == request.model
    assert result.target.api_base == result.settings.api_base == request.api_base
    assert result.target.thinking_enabled is False
    assert result.configured_extension.thinking_enabled is True
    expected_settings = deepcopy(original.defaults.provider.settings)
    expected_settings.model = request.model
    expected_settings.api_base = request.api_base
    assert result.settings == expected_settings
    assert result.application == request.defaults.application
    assert result.secrets == request.defaults.provider.secrets
    assert result.configured_extension == request.defaults.provider.extension
    assert result.settings is not request.defaults.provider.settings
    assert result.application is not request.defaults.application
    assert result.secrets is not request.defaults.provider.secrets
    assert result.configured_extension is not request.defaults.provider.extension

    result.application.compaction.keep_recent_turns = RecentTurnCount(1)
    result.secrets[SecretName("api_key")].value = "changed-copy"
    assert isinstance(result.configured_extension, Extension)
    result.configured_extension.labels.append("changed-copy")
    assert request == original


def test_explicit_empty_values_do_not_fall_back_and_calls_are_independent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_snapshot(monkeypatch)
    request = initial()
    request.model = ModelName("")
    request.api_base = ApiBase("")
    request.thinking_enabled = True
    policy = Policy(request.defaults.provider.name, [])
    first = run(request, policy=policy)
    request.model = ModelName("  mødèl/v2  ")
    second = run(request, policy=policy)

    assert first.target.model == first.settings.model == ""
    assert first.target.api_base == first.settings.api_base == ""
    assert first.target.thinking_enabled is True
    assert second.target.model == second.settings.model == "  mødèl/v2  "
    assert first.settings is not second.settings
    assert first.application is not second.application
    assert first.secrets is not second.secrets
    assert policy.seen == ["", ""]
    assert request.defaults.provider.settings.model == "configured-model"


def test_endpoint_rejection_is_safe_and_never_binds(monkeypatch: pytest.MonkeyPatch) -> None:
    install_snapshot(monkeypatch)
    request = initial()
    policy = Policy(request.defaults.provider.name, [], ValueError("private endpoint detail"))
    pipe = Pipe.get(request).snapshot_defaults()
    with pytest.raises(TargetError, match="^endpoint_rejected$") as caught:
        pipe.validate_endpoint(policy=policy)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True
    assert pipe.container.endpoint_admitted is None
    assert pipe.container.bound is None
    assert pipe.container.snapshot is not None
    assert pipe.container.snapshot.provider.settings.model == "configured-model"
    with pytest.raises(RuntimeError, match="admitted endpoint"):
        pipe.bind_effective_target()


def test_wrong_provider_does_not_consult_endpoint_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    install_snapshot(monkeypatch)
    request = initial()
    policy = Policy(ProviderId("wrong-provider"), [])
    with pytest.raises(TargetError, match="^provider_mismatch$"):
        run(request, policy=policy)
    assert policy.seen == []


def test_endpoint_cancellation_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    install_snapshot(monkeypatch)
    request = initial()
    cancellation = CancelledError()
    policy = Policy(request.defaults.provider.name, [], cancellation)
    with pytest.raises(CancelledError) as caught:
        run(request, policy=policy)
    assert caught.value is cancellation


def test_snapshot_failure_precedes_endpoint_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    failure = ValueError("synthetic snapshot failure")

    def fail_snapshot(value: ActiveConfiguration) -> RequestDefaults:
        raise failure

    monkeypatch.setattr(copying, "run", fail_snapshot)
    request = initial()
    policy = Policy(request.defaults.provider.name, [])
    with pytest.raises(ValueError) as caught:
        run(request, policy=policy)
    assert caught.value is failure
    assert policy.seen == []


@pytest.mark.parametrize("field", ["model", "api_base"])
def test_materialize_rejects_mismatched_common_fields(
    field: Literal["model", "api_base"], monkeypatch: pytest.MonkeyPatch
) -> None:
    install_snapshot(monkeypatch)
    request = initial()
    policy = Policy(request.defaults.provider.name, [])
    pipe = (
        Pipe.get(request)
        .snapshot_defaults()
        .validate_endpoint(policy=policy)
        .bind_effective_target()
    )
    bound = pipe.container.bound
    assert bound is not None
    assert pipe.materialize() is bound
    assert pipe.materialize() is bound
    if field == "model":
        bound.settings.model = "stale-model"
    else:
        bound.settings.api_base = "http://unadmitted.local"
    with pytest.raises(TargetError, match="^inconsistent_target$"):
        pipe.materialize()
    assert policy.seen == [request.api_base]


def test_missing_stage_state_never_materializes_or_binds() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="input"):
        pipe.snapshot_defaults()
    with pytest.raises(RuntimeError, match="private snapshot"):
        pipe.validate_endpoint(policy=Policy(ProviderId("fixture-local"), []))
    with pytest.raises(RuntimeError, match="input, snapshot"):
        pipe.bind_effective_target()
    with pytest.raises(RuntimeError, match="bound target"):
        pipe.materialize()
    request = initial()
    pipe.container.input = request
    pipe.container.endpoint_admitted = True
    with pytest.raises(RuntimeError, match="snapshot"):
        pipe.bind_effective_target()
    pipe.container.snapshot = RequestDefaults(deepcopy(request.defaults))
    pipe.bind_effective_target()
    pipe.container.endpoint_admitted = None
    with pytest.raises(RuntimeError, match="admitted endpoint"):
        pipe.materialize()
