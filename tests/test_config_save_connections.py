"""Seven actual runs, typed leaves and synthetic receipt failures; temporary storage only."""

from _thread import RLock
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from threading import Thread
from typing import Literal, Self

import pytest
from config_encoding_fakes import common_document, install_application_encoder
from test_application_settings_connections import SimulatedApplication, prepare
from test_config_decode_connections import Harness, SimulatedDecode, SimulatedProvider, make_spec

from backend_logic.runtime.config.application.pipeline import Pipe as ApplicationDecoder
from backend_logic.runtime.config.contracts import ConfigError, Configuration
from backend_logic.runtime.config.decode.pipeline import Pipe as Decoder
from backend_logic.runtime.config.encode.contracts import PrivateConfigDocument
from backend_logic.runtime.config.encode.pipeline import Pipe as Encoder
from backend_logic.runtime.config.encode.provider.contracts import PrivateProviderDocument
from backend_logic.runtime.config.encode.provider.pipeline import Pipe as ProviderEncoder
from backend_logic.runtime.config.providers.admit.contracts import Input as ProviderInput
from backend_logic.runtime.config.providers.admit.pipeline import Pipe as ProviderDecoder
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderRecord,
    Registry,
    Secret,
    SecretName,
)
from backend_logic.runtime.config.save.container import Container
from backend_logic.runtime.config.save.contracts import ConfigResultError, Output
from backend_logic.runtime.config.save.pipeline import Pipe
from backend_logic.runtime.config.save.run import run
from backend_logic.storage.files import (
    AtomicWriteError,
    FileStore,
    JsonValue,
    PublicationStatus,
    WriteReceipt,
)

type Case = Literal[
    "configured",
    "reentrant",
    "decode_failure",
    "codec_failure",
    "bad_alias",
    "not_published",
    "not_durable",
    "durable_error",
    "terminal_failure",
    "partial_return",
]


def other_thread_can_acquire(lock: RLock) -> bool:
    acquired: list[bool] = []

    def probe() -> None:
        got = lock.acquire(blocking=False)
        acquired.append(got)
        if got:
            lock.release()

    thread = Thread(target=probe)
    thread.start()
    thread.join(timeout=2)
    assert not thread.is_alive()
    return acquired == [True]


@dataclass
class BrokenExtension:
    thinking_enabled: bool = False

    def snapshot(self) -> Self:
        return deepcopy(self)

    def encode_fields(self) -> dict[str, JsonValue]:
        raise ValueError("synthetic private codec diagnostic")


class SimulatedProviderEncoder(ProviderEncoder):
    def encode_common(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("provider encoding requires admitted record")
        self.container.common = common_document(self.container.input.settings)
        return self

    # The extension callback/error translation is REAL, not replaced by this fake.
    def admit_extension(self) -> Self:
        if (
            self.container.input is None
            or self.container.common is None
            or self.container.extension is None
        ):
            raise RuntimeError("extension fixture requires common/extension/input")
        reserved = set(self.container.common) | set(self.container.input.secrets)
        if reserved.intersection(self.container.extension):
            raise ConfigError("invalid_extension", self.container.input.name)
        self.container.extension_admitted = True
        return self

    def encode_secrets(self) -> Self:
        if (
            self.container.input is None
            or self.container.common is None
            or self.container.extension is None
        ):
            raise RuntimeError("private serialization requires complete admitted fields")
        assert self.container.extension_admitted is True
        document = {**self.container.common, **self.container.extension}
        for name, secret in self.container.input.secrets.items():
            if name in document and document[name] != secret.value:
                raise ConfigError("invalid_provider", self.container.input.name)
            document[name] = secret.value
        self.container.document = deepcopy(document)
        return self

    def materialize(self) -> PrivateProviderDocument:
        if self.container.document is None:
            raise RuntimeError("private provider output requires secret serialization")
        return PrivateProviderDocument(self.container.document)


class SimulatedEncoder(Encoder):
    # Both application/provider calls inherit the REAL parent implementations.
    def materialize(self) -> PrivateConfigDocument:
        if self.container.input is None or self.container.application is None:
            raise RuntimeError("private config output requires input/application fields")
        assert set(self.container.providers) == set(self.container.input.providers)
        providers = dict[str, JsonValue](self.container.providers.items())
        app = self.container.application
        document: dict[str, JsonValue] = {
            "schema_version": self.container.input.schema_version,
            "active_provider": self.container.input.active_provider,
            "language": app["language"],
            "compaction_keep_recent_turns": app["compaction_keep_recent_turns"],
            "automatic_compaction_enabled": app["automatic_compaction_enabled"],
            "automatic_compaction_threshold_percent": app["automatic_compaction_threshold_percent"],
            "auto_event_enabled": app["auto_event_enabled"],
            "auto_event_base_probability": app["auto_event_base_probability"],
            "auto_event_growth_per_quiet_turn": app["auto_event_growth_per_quiet_turn"],
            "auto_event_max_probability": app["auto_event_max_probability"],
            "autonomous_burst_max_beats": app["autonomous_burst_max_beats"],
            "roteiro_enabled": app["roteiro_enabled"],
            "character_roteiro_alignment_enabled": app["character_roteiro_alignment_enabled"],
            "providers": providers,
        }
        return PrivateConfigDocument(document)


@dataclass
class Simulation(Container):
    case: Case = "configured"
    lock: RLock | None = None
    writes: int = 0
    failure: AtomicWriteError | None = None


class SimulatedSave(Pipe):
    def __init__(self) -> None:
        self.container: Simulation = Simulation()

    def decode_config(self, *, registry: Registry) -> Self:
        assert self.container.lock is not None
        assert not other_thread_can_acquire(self.container.lock)
        super().decode_config(registry=registry)
        configuration = self.container.configuration
        assert configuration is not None
        record = configuration.providers[ProviderId("cloud-fixture")]
        if self.container.case == "codec_failure":
            record.extension = BrokenExtension()
        if self.container.case == "bad_alias":
            record.secrets[SecretName("model")] = Secret("inconsistent-private-model")
        return self

    # encode_config inherits the REAL private encoder integration.
    def commit(self, *, store: FileStore, relative_path: Literal["config.json"]) -> Self:
        if self.container.document is None or self.container.lock is None:
            raise RuntimeError("write fixture requires encoded document and owner lock")
        assert relative_path == "config.json"
        assert not other_thread_can_acquire(self.container.lock)
        self.container.writes += 1
        case = self.container.case
        if case == "not_published":
            receipt = WriteReceipt(store.path(relative_path), PublicationStatus.NOT_PUBLISHED, None)
        else:
            receipt = store.write_json(relative_path, self.container.document)
            if case in {"not_durable", "partial_return"}:
                # Synthetic *knowledge* of durability, not a claim that fsync actually failed.
                receipt = WriteReceipt(
                    receipt.path, PublicationStatus.PUBLISHED_NOT_DURABLE, receipt.size_bytes
                )
        if case in {"not_published", "not_durable", "durable_error"}:
            self.container.failure = AtomicWriteError(receipt, "synthetic")
            raise self.container.failure
        self.container.receipt = receipt
        return self

    def materialize(self) -> Output:
        if self.container.configuration is None or self.container.receipt is None:
            raise RuntimeError("save output requires admitted configuration and receipt")
        if self.container.case == "terminal_failure":
            raise RuntimeError("synthetic terminal failure")
        if self.container.receipt.status is not PublicationStatus.DURABLE:
            raise RuntimeError("non-durable receipt is not success")
        return Output(
            self.container.configuration, PublicationStatus.DURABLE, self.container.receipt
        )


@pytest.mark.parametrize(
    "case",
    [
        "configured",
        "reentrant",
        "decode_failure",
        "codec_failure",
        "bad_alias",
        "not_published",
        "not_durable",
        "durable_error",
        "terminal_failure",
        "partial_return",
    ],
)
def test_save_runs_validate_encode_and_publish_once_under_owner_lock(
    case: Case, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    cloud = make_spec(ProviderId("cloud-fixture"), cloud=True, number=1, events=events)
    oauth = make_spec(ProviderId("addon.oauth"), cloud=False, number=2, events=events)
    registry = Registry((cloud, oauth))
    harness = Harness("configured", {cloud.name: cloud, oauth.name: oauth}, events)
    application = prepare("configured")
    document = application.document
    assert isinstance(document, dict)
    document["active_provider"] = "unknown" if case == "decode_failure" else cloud.name
    document["providers"] = {
        cloud.name: deepcopy(cloud.document),
        oauth.name: deepcopy(oauth.document),
    }
    before = deepcopy(document)
    lock = RLock()
    store = FileStore(tmp_path)
    saving = SimulatedSave()
    saving.container.case, saving.container.lock = case, lock
    app_decoder = SimulatedApplication()
    app_decoder.container.fixture = application

    def save_factory(initial: JsonValue) -> Pipe:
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

    monkeypatch.setattr(Pipe, "get", staticmethod(save_factory))
    monkeypatch.setattr(Decoder, "get", staticmethod(decode_factory))
    monkeypatch.setattr(ApplicationDecoder, "get", staticmethod(app_factory))
    monkeypatch.setattr(ProviderDecoder, "get", staticmethod(provider_factory))
    monkeypatch.setattr(Encoder, "get", staticmethod(encoder_factory))
    monkeypatch.setattr(ProviderEncoder, "get", staticmethod(provider_encoder_factory))
    install_application_encoder(monkeypatch)
    with lock if case == "reentrant" else nullcontext():
        if case in {"configured", "reentrant"}:
            result = run(document, registry=registry, store=store, lock=lock)
            assert result.publication is PublicationStatus.DURABLE
            assert result.configuration.application == application.expected
            assert result.configuration.providers[oauth.name].settings.model == ""
        elif case in {"decode_failure", "codec_failure", "bad_alias"}:
            with pytest.raises(ConfigError) as error:
                run(document, registry=registry, store=store, lock=lock)
            assert (
                error.value.code
                == {
                    "decode_failure": "unknown_provider",
                    "codec_failure": "invalid_extension",
                    "bad_alias": "invalid_provider",
                }[case]
            )
        elif case in {"not_published", "not_durable", "durable_error"}:
            with pytest.raises(AtomicWriteError) as failure:
                run(document, registry=registry, store=store, lock=lock)
            assert failure.value is saving.container.failure
            assert (
                failure.value.receipt.status
                is {
                    "not_published": PublicationStatus.NOT_PUBLISHED,
                    "not_durable": PublicationStatus.PUBLISHED_NOT_DURABLE,
                    "durable_error": PublicationStatus.DURABLE,
                }[case]
            )
        else:
            with pytest.raises(ConfigResultError) as terminal:
                run(document, registry=registry, store=store, lock=lock)
            assert terminal.value.receipt is saving.container.receipt
            assert isinstance(terminal.value.__cause__, RuntimeError)
            assert terminal.value.receipt.status is (
                PublicationStatus.DURABLE
                if case == "terminal_failure"
                else PublicationStatus.PUBLISHED_NOT_DURABLE
            )
    assert other_thread_can_acquire(lock)
    assert document == before
    prewrite_failure = case in {"decode_failure", "codec_failure", "bad_alias"}
    assert saving.container.writes == (0 if prewrite_failure else 1)
    if prewrite_failure or case == "not_published":
        assert not (tmp_path / "config.json").exists()
    else:
        stored = store.read_json("config.json")
        assert stored == saving.container.document
        assert isinstance(stored, dict)
        providers = stored["providers"]
        assert isinstance(providers, dict)
        stored_cloud = providers[cloud.name]
        assert isinstance(stored_cloud, dict)
        assert stored_cloud["api_key"] == "synthetic-not-an-account"
        assert "api_key_configured" not in stored_cloud
        assert stored_cloud["fixture_policy"] == "policy-1"
        expected_cloud = deepcopy(cloud.document)
        expected_cloud["api_key"] = "synthetic-not-an-account"
        assert stored_cloud == expected_cloud
        assert providers[oauth.name] == oauth.document
        assert stored["language"] == "English" and stored["schema_version"] == 2
        assert stored["character_roteiro_alignment_enabled"] is True
        assert stored["roteiro_enabled"] is False
