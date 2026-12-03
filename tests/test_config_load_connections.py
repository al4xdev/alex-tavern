"""Actual load/default/save/codec graph with finite fixtures; no owner data or providers."""

from _thread import RLock
from copy import deepcopy
from pathlib import Path
from typing import Literal, Self

import pytest
from config_encoding_fakes import install_application_encoder
from test_application_settings_connections import Fixture, SimulatedApplication, prepare
from test_config_decode_connections import Harness, SimulatedDecode, SimulatedProvider, make_spec
from test_config_save_connections import (
    SimulatedEncoder,
    SimulatedProviderEncoder,
    SimulatedSave,
    other_thread_can_acquire,
)

from backend_logic.runtime.config.application.contracts import (
    ApplicationSettings,
    AutoEventPolicy,
    AutonomousBeatLimit,
    CompactionPolicy,
    Probability,
    RecentTurnCount,
    SettingsError,
    StoryDirection,
    ThresholdPercent,
)
from backend_logic.runtime.config.application.pipeline import Pipe as ApplicationDecoder
from backend_logic.runtime.config.contracts import ConfigError, Configuration
from backend_logic.runtime.config.decode.pipeline import Pipe as Decoder
from backend_logic.runtime.config.defaults.contracts import DefaultCandidate
from backend_logic.runtime.config.defaults.pipeline import Pipe as Defaults
from backend_logic.runtime.config.encode.pipeline import Pipe as Encoder
from backend_logic.runtime.config.encode.provider.pipeline import Pipe as ProviderEncoder
from backend_logic.runtime.config.load.contracts import Created, Existing, Found, Missing, Output
from backend_logic.runtime.config.load.pipeline import Pipe
from backend_logic.runtime.config.load.run import run
from backend_logic.runtime.config.providers.admit.contracts import Input as ProviderInput
from backend_logic.runtime.config.providers.admit.pipeline import Pipe as ProviderDecoder
from backend_logic.runtime.config.providers.contracts import ProviderId, ProviderRecord, Registry
from backend_logic.runtime.config.save.contracts import ConfigResultError
from backend_logic.runtime.config.save.pipeline import Pipe as Save
from backend_logic.storage.files import (
    AtomicWriteError,
    FileStore,
    JsonValue,
    PublicationStatus,
    WriteReceipt,
)

type Case = Literal[
    "existing",
    "missing",
    "null",
    "corrupt",
    "io_error",
    "wrong_schema",
    "bad_defaults",
    "default_callback_error",
    "not_published",
    "not_durable",
    "save_terminal_failure",
    "load_terminal_failure",
    "missing_distribution",
]


class CountingStore(FileStore):
    def __init__(self, root: Path, case: Case) -> None:
        super().__init__(root)
        self.case = case
        self.reads = 0
        self.writes = 0

    def read_json(self, relative: str) -> JsonValue:
        self.reads += 1
        if self.case == "io_error":
            raise PermissionError("synthetic read refusal")
        return super().read_json(relative)

    def write_json(self, relative: str, value: JsonValue) -> WriteReceipt:
        self.writes += 1
        return super().write_json(relative, value)


class SimulatedDefaults(Defaults):
    def prepare_application(
        self,
        *,
        language: str,
        compaction: CompactionPolicy,
        auto_events: AutoEventPolicy,
        autonomous_burst_max_beats: AutonomousBeatLimit,
        direction: StoryDirection,
    ) -> Self:
        self.container.application = ApplicationSettings(
            language,
            deepcopy(compaction),
            deepcopy(auto_events),
            autonomous_burst_max_beats,
            deepcopy(direction),
        )
        assert self.container.application == distribution_settings()
        return self

    # Application encoding and spec.default_document callbacks inherit REAL handoffs.
    def select_active(self, *, name: ProviderId) -> Self:
        if self.container.input is None or self.container.fields is None:
            raise RuntimeError("default selection requires registry and encoded application")
        assert name == ProviderId("llama_cpp")
        names = [spec.name for spec in self.container.input.entries]
        if name not in names:
            raise ConfigError("unknown_provider")
        assert len(set(names)) == len(names) and all(names)
        self.container.active_provider = name
        return self

    def materialize(self, *, schema_version: Literal[2]) -> DefaultCandidate:
        if (
            self.container.fields is None
            or self.container.active_provider is None
            or self.container.input is None
        ):
            raise RuntimeError("default candidate requires complete application and registry")
        assert set(self.container.provider_documents) == {
            spec.name for spec in self.container.input.entries
        }
        app = self.container.fields
        providers = dict[str, JsonValue](self.container.provider_documents.items())
        return DefaultCandidate(
            {
                "schema_version": schema_version,
                "active_provider": self.container.active_provider,
                "language": app["language"],
                "compaction_keep_recent_turns": app["compaction_keep_recent_turns"],
                "automatic_compaction_enabled": app["automatic_compaction_enabled"],
                "automatic_compaction_threshold_percent": app[
                    "automatic_compaction_threshold_percent"
                ],
                "auto_event_enabled": app["auto_event_enabled"],
                "auto_event_base_probability": app["auto_event_base_probability"],
                "auto_event_growth_per_quiet_turn": app["auto_event_growth_per_quiet_turn"],
                "auto_event_max_probability": app["auto_event_max_probability"],
                "autonomous_burst_max_beats": app["autonomous_burst_max_beats"],
                "roteiro_enabled": app["roteiro_enabled"],
                "character_roteiro_alignment_enabled": app["character_roteiro_alignment_enabled"],
                "providers": providers,
            }
        )


class SimulatedLoad(Pipe):
    def read_current(self, *, relative_path: Literal["config.json"]) -> Self:
        if self.container.input is None:
            raise RuntimeError("read requires store")
        try:
            value = self.container.input.read_json(relative_path)
        except FileNotFoundError:
            self.container.read = Missing()
        else:
            self.container.read = Found(value)
        return self

    # Existing decode, default creation, save and resource handoffs remain REAL.
    def materialize(self) -> Output:
        if self.container.configuration is None:
            raise RuntimeError("load output requires admitted config")
        if isinstance(self.container.read, Found):
            assert self.container.created is None
            return Existing(self.container.configuration)
        assert isinstance(self.container.read, Missing)
        created = self.container.created
        if created is None:
            raise RuntimeError("created output requires completed child save")
        assert created.publication is created.receipt.status is PublicationStatus.DURABLE
        if (
            isinstance(self.container.input, CountingStore)
            and self.container.input.case == "load_terminal_failure"
        ):
            raise RuntimeError("synthetic load result failure")
        return Created(self.container.configuration, created.publication, created.receipt)


def distribution_settings() -> ApplicationSettings:
    return ApplicationSettings(
        "Portuguese",
        CompactionPolicy(RecentTurnCount(200), False, ThresholdPercent(80)),
        AutoEventPolicy(True, Probability(0.05), Probability(0.12), Probability(0.85)),
        AutonomousBeatLimit(6),
        StoryDirection(False, False),
    )


@pytest.mark.parametrize(
    "case",
    [
        "existing",
        "missing",
        "null",
        "corrupt",
        "io_error",
        "wrong_schema",
        "bad_defaults",
        "default_callback_error",
        "not_published",
        "not_durable",
        "save_terminal_failure",
        "load_terminal_failure",
        "missing_distribution",
    ],
)
def test_load_distinguishes_missing_from_invalid_and_preserves_child_write_evidence(
    case: Case, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    present = case in {"existing", "null", "corrupt", "io_error", "wrong_schema"}
    events: list[str] = []
    local = make_spec(ProviderId("llama_cpp"), cloud=False, number=1, events=events)
    cloud = make_spec(ProviderId("cloud-fixture"), cloud=True, number=2, events=events)
    oauth = make_spec(ProviderId("addon.oauth"), cloud=False, number=3, events=events)
    if not present:
        cloud.document["api_key"] = ""
    if case == "bad_defaults":
        cloud.reject_endpoint = True
    specs = (cloud, oauth) if case == "missing_distribution" else (local, cloud, oauth)
    registry = Registry(specs)
    harness = Harness("configured", {spec.name: spec for spec in (local, cloud, oauth)}, events)
    application = prepare("configured")
    if present:
        document = application.document
        assert isinstance(document, dict)
        document["active_provider"] = cloud.name
        document["providers"] = {spec.name: deepcopy(spec.document) for spec in specs}
        if case == "wrong_schema":
            document["schema_version"] = 1
            application.failed_field = "schema_version"
    else:
        # Independently named literal fixture: first boot is NOT optional-field admission defaults.
        document = {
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
            "providers": {spec.name: deepcopy(spec.document) for spec in specs},
        }
        application = Fixture(document, distribution_settings(), None)
    store = CountingStore(tmp_path, case)
    if present:
        if case == "corrupt":
            store.write_bytes("config.json", b"{broken")
        else:
            FileStore.write_json(store, "config.json", None if case == "null" else document)
    before = store.read_bytes("config.json") if present else None
    input_snapshot = deepcopy(document)
    lock = RLock()
    loading = SimulatedLoad()
    saving = SimulatedSave()
    saving.container.lock = lock
    if case == "not_published":
        saving.container.case = "not_published"
    elif case == "not_durable":
        saving.container.case = "not_durable"
    elif case == "save_terminal_failure":
        saving.container.case = "terminal_failure"
    app_decoder = SimulatedApplication()
    app_decoder.container.fixture = application

    def load_factory(initial: FileStore) -> Pipe:
        assert not other_thread_can_acquire(lock)
        loading.container.input = initial
        return loading

    def save_factory(initial: JsonValue) -> Save:
        saving.container.input = initial
        return saving

    def decode_factory(initial: JsonValue) -> Decoder:
        pipe = SimulatedDecode()
        pipe.container.input = initial
        return pipe

    def app_factory(initial: JsonValue) -> ApplicationDecoder:
        app_decoder.container.input = initial
        return app_decoder

    def provider_factory(initial: ProviderInput) -> ProviderDecoder:
        pipe = SimulatedProvider()
        pipe.container.input, pipe.container.harness = initial, harness
        return pipe

    def encoder_factory(initial: Configuration) -> Encoder:
        pipe = SimulatedEncoder()
        pipe.container.input = initial
        return pipe

    def provider_encoder_factory(initial: ProviderRecord) -> ProviderEncoder:
        pipe = SimulatedProviderEncoder()
        pipe.container.input = initial
        return pipe

    def broken_default() -> JsonValue:
        events.append("defaults:cloud-fixture")
        raise ValueError("synthetic adapter default failure")

    if case == "default_callback_error":
        monkeypatch.setattr(cloud, "default_document", broken_default)
    from backend_logic.runtime.config.defaults import run as defaults_module

    monkeypatch.setattr(defaults_module, "Pipe", SimulatedDefaults)
    monkeypatch.setattr(Pipe, "get", staticmethod(load_factory))
    monkeypatch.setattr(Save, "get", staticmethod(save_factory))
    monkeypatch.setattr(Decoder, "get", staticmethod(decode_factory))
    monkeypatch.setattr(ApplicationDecoder, "get", staticmethod(app_factory))
    monkeypatch.setattr(ProviderDecoder, "get", staticmethod(provider_factory))
    monkeypatch.setattr(Encoder, "get", staticmethod(encoder_factory))
    monkeypatch.setattr(ProviderEncoder, "get", staticmethod(provider_encoder_factory))
    install_application_encoder(monkeypatch)
    if case in {"existing", "missing"}:
        result = run(store, registry=registry, lock=lock)
        assert result.configuration.application == application.expected
        if case == "existing":
            assert isinstance(result, Existing)
            assert result.configuration.active_provider == cloud.name
            assert store.writes == 0 and events[0] == "endpoint:llama_cpp"
        else:
            assert isinstance(result, Created)
            assert result.receipt is saving.container.receipt
            assert result.publication is result.receipt.status is PublicationStatus.DURABLE
            assert result.configuration.active_provider == local.name
            assert store.writes == 1
            assert events[:3] == [
                "defaults:llama_cpp",
                "defaults:cloud-fixture",
                "defaults:addon.oauth",
            ]
            assert sum(event.startswith("defaults:") for event in events) == 3
    elif case in {"not_published", "not_durable"}:
        with pytest.raises(AtomicWriteError) as write_failure:
            run(store, registry=registry, lock=lock)
        assert write_failure.value is saving.container.failure
    elif case in {"save_terminal_failure", "load_terminal_failure"}:
        with pytest.raises(ConfigResultError) as result_failure:
            run(store, registry=registry, lock=lock)
        assert result_failure.value.receipt is saving.container.receipt
        assert result_failure.value.receipt.status is PublicationStatus.DURABLE
        assert store.writes == 1
        if case == "save_terminal_failure":
            assert loading.container.created is None
        else:
            assert loading.container.created is not None
    elif case == "io_error":
        with pytest.raises(PermissionError):
            run(store, registry=registry, lock=lock)
    elif case in {"corrupt", "default_callback_error"}:
        with pytest.raises(ValueError):
            run(store, registry=registry, lock=lock)
    elif case == "wrong_schema":
        with pytest.raises(SettingsError) as settings_failure:
            run(store, registry=registry, lock=lock)
        assert settings_failure.value.field == "schema_version"
    else:
        with pytest.raises(ConfigError) as config_failure:
            run(store, registry=registry, lock=lock)
        assert (
            config_failure.value.code
            == {
                "null": "invalid_document",
                "bad_defaults": "endpoint_rejected",
                "missing_distribution": "unknown_provider",
            }[case]
        )
    assert store.reads == 1
    assert other_thread_can_acquire(lock)
    assert document == input_snapshot
    if present:
        assert store.read_bytes("config.json") == before
        assert store.writes == 0
        assert not any(event.startswith("defaults:") for event in events)
    elif case in {"missing", "not_durable", "save_terminal_failure", "load_terminal_failure"}:
        assert FileStore.read_json(store, "config.json") == document
        assert saving.container.writes == 1
    else:
        assert not (tmp_path / "config.json").exists()
    if case == "null":
        assert isinstance(loading.container.read, Found) and loading.container.read.document is None
