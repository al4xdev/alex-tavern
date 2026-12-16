"""Active selection and per-call defaults exercise their REAL shared snapshot run."""

from copy import deepcopy
from dataclasses import dataclass
from typing import Literal, Self

import pytest
from test_application_settings_connections import prepare
from test_config_decode_connections import make_spec

from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.active.pipeline import Pipe as Select
from backend_logic.runtime.config.active.request.container import Container as RequestContainer
from backend_logic.runtime.config.active.request.contracts import RequestDefaults
from backend_logic.runtime.config.active.request.pipeline import Pipe as Request
from backend_logic.runtime.config.active.request.run import run as request
from backend_logic.runtime.config.active.run import run
from backend_logic.runtime.config.active.snapshot.pipeline import Pipe as Snapshot
from backend_logic.runtime.config.contracts import ConfigError, Configuration
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderRecord,
    Secret,
    SecretName,
)
from backend_logic.storage.files import JsonValue

type Case = Literal[
    "cloud",
    "oauth",
    "unknown_active",
    "identity_mismatch",
    "snapshot_error",
    "thinking_changed",
    "request_snapshot_error",
    "request_result_error",
]


@dataclass
class Extension:
    thinking_enabled: bool
    label: str
    levels: list[int]
    # Observer/fault controls belong only to this fake, not serialized adapter settings.
    copies: int = 0
    codecs: int = 0
    fail_after: int | None = None
    flip: bool = False

    def snapshot(self) -> Self:
        if self.fail_after is not None and self.copies >= self.fail_after:
            raise ValueError("synthetic-private-snapshot-diagnostic")
        copied = deepcopy(self)
        copied.copies += 1
        if self.flip:
            copied.thinking_enabled = not self.thinking_enabled
        return copied

    def encode_fields(self) -> dict[str, JsonValue]:
        self.codecs += 1
        levels: list[JsonValue] = list(self.levels)
        return {"thinking_enabled": self.thinking_enabled, "label": self.label, "levels": levels}


class SimulatedSelect(Select):
    def select_provider(self) -> Self:
        current = self.container.input
        if current is None:
            raise RuntimeError("selection requires canonical input")
        if current.active_provider not in current.providers:
            raise ConfigError("unknown_provider")
        provider = current.providers[current.active_provider]
        if provider.name != current.active_provider:
            raise ConfigError("invalid_provider", current.active_provider)
        self.container.selection = ActiveConfiguration(current.application, provider)
        return self

    # snapshot_configuration inherits the REAL child call.
    def materialize(self) -> ActiveConfiguration:
        if self.container.snapshot is None:
            raise RuntimeError("selection requires completed snapshot")
        assert self.container.snapshot is not self.container.selection
        return self.container.snapshot


class SimulatedSnapshot(Snapshot):
    def detach_known_fields(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("snapshot requires input")
        self.container.application = deepcopy(self.container.input.application)
        self.container.settings = deepcopy(self.container.input.provider.settings)
        self.container.secrets = deepcopy(self.container.input.provider.secrets)
        return self

    # snapshot_extension inherits the REAL owning adapter port call/error translation.
    def confirm_snapshot(self) -> Self:
        if self.container.input is None or self.container.extension is None:
            raise RuntimeError("snapshot confirmation requires extension")
        if (
            self.container.extension.thinking_enabled
            != self.container.input.provider.extension.thinking_enabled
        ):
            raise ConfigError("invalid_extension", self.container.input.provider.name)
        self.container.snapshot_confirmed = True
        return self

    def materialize(self) -> ActiveConfiguration:
        if (
            self.container.input is None
            or self.container.application is None
            or self.container.settings is None
            or self.container.secrets is None
            or self.container.extension is None
        ):
            raise RuntimeError("snapshot output requires complete detached fields")
        assert self.container.snapshot_confirmed is True
        return ActiveConfiguration(
            self.container.application,
            ProviderRecord(
                self.container.input.provider.name,
                self.container.settings,
                self.container.secrets,
                self.container.extension,
            ),
        )


@dataclass
class RequestSimulation(RequestContainer):
    fail_result: bool = False


class SimulatedRequest(Request):
    def __init__(self) -> None:
        self.container: RequestSimulation = RequestSimulation()

    def materialize(self) -> RequestDefaults:
        if self.container.snapshot is None:
            raise RuntimeError("call defaults require completed snapshot")
        if self.container.fail_result:
            raise RuntimeError("synthetic request defaults result failure")
        return RequestDefaults(self.container.snapshot)


@pytest.mark.parametrize(
    "case",
    [
        "cloud",
        "oauth",
        "unknown_active",
        "identity_mismatch",
        "snapshot_error",
        "thinking_changed",
        "request_snapshot_error",
        "request_result_error",
    ],
)
def test_selection_and_each_call_own_private_settings_without_serialization(
    case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud_spec = make_spec(ProviderId("cloud-fixture"), cloud=True, number=1, events=[])
    oauth_spec = make_spec(ProviderId("addon.oauth"), cloud=False, number=2, events=[])
    cloud_extension = Extension(True, "cloud-settings", [2, 5])
    oauth_extension = Extension(False, "oauth-settings", [3, 8])
    cloud = ProviderRecord(
        cloud_spec.name,
        deepcopy(cloud_spec.common),
        {
            SecretName("api_key"): Secret("fixture-private-only"),
        },
        cloud_extension,
    )
    oauth = ProviderRecord(oauth_spec.name, deepcopy(oauth_spec.common), {}, oauth_extension)
    chosen, inactive = (oauth, cloud) if case == "oauth" else (cloud, oauth)
    chosen_extension = oauth_extension if case == "oauth" else cloud_extension
    inactive_extension = cloud_extension if case == "oauth" else oauth_extension
    inactive_extension.fail_after = 0  # Selecting one must never snapshot inactive providers.
    if case == "snapshot_error":
        chosen_extension.fail_after = 0
    elif case == "request_snapshot_error":
        chosen_extension.fail_after = 1
    elif case == "thinking_changed":
        chosen_extension.flip = True
    current = Configuration(
        2,
        prepare("configured").expected,
        chosen.name,
        {
            cloud.name: cloud,
            oauth.name: oauth,
        },
    )
    if case == "unknown_active":
        current.active_provider = ProviderId("not-registered")
    elif case == "identity_mismatch":
        chosen.name = inactive.name
    before = deepcopy(current)
    snapshots: list[SimulatedSnapshot] = []
    calls: list[SimulatedRequest] = []

    def snapshot_factory(initial: ActiveConfiguration) -> Snapshot:
        pipe = SimulatedSnapshot()
        pipe.container.input = initial
        snapshots.append(pipe)
        return pipe

    def request_factory(initial: ActiveConfiguration) -> Request:
        pipe = SimulatedRequest()
        pipe.container.input = initial
        pipe.container.fail_result = case == "request_result_error"
        calls.append(pipe)
        return pipe

    from backend_logic.runtime.config.active import run as select_module

    monkeypatch.setattr(select_module, "Pipe", SimulatedSelect)
    monkeypatch.setattr(Snapshot, "get", staticmethod(snapshot_factory))
    monkeypatch.setattr(Request, "get", staticmethod(request_factory))
    if case in {"unknown_active", "identity_mismatch", "snapshot_error", "thinking_changed"}:
        with pytest.raises(ConfigError) as failure:
            run(current)
        assert (
            failure.value.code
            == {
                "unknown_active": "unknown_provider",
                "identity_mismatch": "invalid_provider",
                "snapshot_error": "invalid_extension",
                "thinking_changed": "invalid_extension",
            }[case]
        )
        if case == "snapshot_error":
            assert isinstance(failure.value.__cause__, ValueError)
            assert "private-snapshot" not in str(failure.value)
    else:
        active = run(current)
        assert active.provider.name == chosen.name
        assert active.provider.settings == chosen.settings
        assert active.provider.secrets == chosen.secrets
        assert active.application == current.application
        active_extension = active.provider.extension
        assert isinstance(active_extension, Extension) and active_extension.copies == 1
        assert active_extension.levels == chosen_extension.levels
        assert active_extension.thinking_enabled is chosen_extension.thinking_enabled
        if case == "request_snapshot_error":
            with pytest.raises(ConfigError):
                request(active)
            assert calls[-1].container.snapshot is None
        elif case == "request_result_error":
            with pytest.raises(RuntimeError, match="defaults result failure"):
                request(active)
            assert calls[-1].container.snapshot is not None
        else:
            first, second = request(active), request(active)
            assert first == second and first is not second
            assert first.provider.settings.model == chosen.settings.model
            assert first.provider.settings.api_base == chosen.settings.api_base
            first_extension, second_extension = first.provider.extension, second.provider.extension
            assert isinstance(first_extension, Extension) and isinstance(
                second_extension, Extension
            )
            assert first_extension.copies == second_extension.copies == 2
            assert first_extension.codecs == second_extension.codecs == 0
            first.provider.settings.model = "request-local-model"
            first.application.compaction.automatic_enabled = (
                not active.application.compaction.automatic_enabled
            )
            first.application.language = "request-local-language"
            first_extension.levels.append(99)
            first_extension.label = "request-local-policy"
            if first.provider.secrets:
                first.provider.secrets[SecretName("api_key")].value = "request-local-secret"
            assert second.application == active.application
            assert second.provider.settings == active.provider.settings
            assert second.provider.secrets == active.provider.secrets
            assert second_extension.levels == active_extension.levels == chosen_extension.levels
            assert second_extension.label == active_extension.label == chosen_extension.label
            if case == "oauth":
                assert second.provider.settings.model == "" and second.provider.secrets == {}
                assert second.provider.extension.thinking_enabled is False
        assert active.provider.settings == chosen.settings
        assert active.application == current.application
    assert current == before
    assert chosen_extension.copies == inactive_extension.copies == 0
    assert chosen_extension.codecs == inactive_extension.codecs == 0
    assert not cloud_spec.events and not oauth_spec.events
    expected_snapshots = (
        0
        if case in {"unknown_active", "identity_mismatch"}
        else 3
        if case in {"cloud", "oauth"}
        else 2
        if case in {"request_snapshot_error", "request_result_error"}
        else 1
    )
    assert len(snapshots) == expected_snapshots
