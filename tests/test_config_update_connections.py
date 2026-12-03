"""Real update/merge/load/default/save graph; finite typed leaves and temporary storage only."""

from _thread import RLock
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

import pytest
from config_encoding_fakes import install_application_encoder
from test_application_settings_connections import Fixture, SimulatedApplication, prepare
from test_config_decode_connections import Harness, SimulatedDecode, SimulatedProvider, make_spec
from test_config_load_connections import (
    CountingStore,
    SimulatedDefaults,
    SimulatedLoad,
    distribution_settings,
)
from test_config_save_connections import (
    SimulatedEncoder,
    SimulatedProviderEncoder,
    SimulatedSave,
    other_thread_can_acquire,
)

from backend_logic.runtime.config.application.pipeline import Pipe as ApplicationDecoder
from backend_logic.runtime.config.contracts import ConfigError, Configuration
from backend_logic.runtime.config.decode.pipeline import Pipe as Decoder
from backend_logic.runtime.config.encode.pipeline import Pipe as Encoder
from backend_logic.runtime.config.encode.provider.pipeline import Pipe as ProviderEncoder
from backend_logic.runtime.config.providers.admit.contracts import Input as ProviderInput
from backend_logic.runtime.config.providers.admit.pipeline import Pipe as ProviderDecoder
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderRecord,
    ProviderSpec,
    Registry,
    SecretName,
)
from backend_logic.runtime.config.save.contracts import ConfigResultError
from backend_logic.runtime.config.save.pipeline import Pipe as Save
from backend_logic.runtime.config.update.container import Container
from backend_logic.runtime.config.update.contracts import Output, UpdateError
from backend_logic.runtime.config.update.merge.container import Container as MergeContainer
from backend_logic.runtime.config.update.merge.contracts import Input as MergeInput
from backend_logic.runtime.config.update.merge.contracts import UpdateCandidate
from backend_logic.runtime.config.update.merge.pipeline import Pipe as Merge
from backend_logic.runtime.config.update.pipeline import Pipe
from backend_logic.runtime.config.update.run import run
from backend_logic.storage.files import AtomicWriteError, FileStore, JsonValue, PublicationStatus

type Case = Literal[
    "omitted_secret",
    "blank_secret",
    "nonstring_secret",
    "replace_secret",
    "omitted_provider",
    "invalid_provider",
    "merge_failure",
    "not_published",
    "not_durable",
    "result_failure",
    "load_error",
    "created_bad_update",
    "created_success",
    "creation_write_failure",
    "save_terminal_failure",
    "created_not_published",
]


@dataclass
class MergeSimulation(MergeContainer):
    fail_result: bool = False


class SimulatedMerge(Merge):
    def __init__(self) -> None:
        self.container: MergeSimulation = MergeSimulation()

    def detach_submission(self) -> Self:
        assert self.container.input is not None
        self.container.document = deepcopy(self.container.input.submission)
        return self

    def use_server_schema(self) -> Self:
        assert self.container.input is not None and self.container.document is not None
        self.container.document["schema_version"] = self.container.input.current.schema_version
        self.container.schema_assigned = True
        return self

    def preserve_provider_secrets(self, *, spec: ProviderSpec) -> Self:
        assert self.container.input is not None and self.container.document is not None
        assert self.container.schema_assigned is True
        providers = self.container.document.get("providers")
        if isinstance(providers, dict):
            row = providers.get(spec.name)
            if isinstance(row, dict):
                current = self.container.input.current.providers[spec.name]
                for name in spec.secret_fields:
                    value = row.get(name)
                    if not isinstance(value, str) or not value.strip():
                        row[name] = current.secrets[name].value
        self.container.visited.add(spec.name)
        return self

    def materialize(self, *, registry: Registry) -> UpdateCandidate:
        assert self.container.document is not None
        assert self.container.schema_assigned is True
        assert self.container.visited == {spec.name for spec in registry.entries}
        if self.container.fail_result:
            raise ValueError("synthetic private merge diagnostic")
        return UpdateCandidate(self.container.document)


@dataclass
class Simulation(Container):
    fail_result: bool = False


class SimulatedUpdate(Pipe):
    def __init__(self) -> None:
        self.container: Simulation = Simulation()

    # All load/merge/save calls and receipt capture inherit REAL parent implementations.
    def materialize(self) -> Output:
        assert self.container.completed == "save"
        saved = self.container.saved
        assert saved is not None and saved.receipt is self.container.replacement_receipt
        assert saved.publication is saved.receipt.status is PublicationStatus.DURABLE
        if self.container.fail_result:
            raise RuntimeError("synthetic update result failure")
        return Output(
            saved.configuration, saved.publication, self.container.creation_receipt, saved.receipt
        )


@pytest.mark.parametrize(
    "case",
    [
        "omitted_secret",
        "blank_secret",
        "nonstring_secret",
        "replace_secret",
        "omitted_provider",
        "invalid_provider",
        "merge_failure",
        "not_published",
        "not_durable",
        "result_failure",
        "load_error",
        "created_bad_update",
        "created_success",
        "creation_write_failure",
        "save_terminal_failure",
        "created_not_published",
    ],
)
def test_update_retains_only_declared_secrets_and_preserves_each_publication(
    case: Case, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    absent = case in {
        "created_bad_update",
        "created_success",
        "creation_write_failure",
        "created_not_published",
    }
    events: list[str] = []
    local = make_spec(ProviderId("llama_cpp"), cloud=False, number=1, events=events)
    cloud = make_spec(ProviderId("cloud-fixture"), cloud=True, number=2, events=events)
    cloud.secret_fields = (SecretName("api_key"), SecretName("secondary_key"))
    cloud.document["api_key"], cloud.document["secondary_key"] = "", ""
    old_cloud, new_cloud = deepcopy(cloud), deepcopy(cloud)
    old_cloud.document["api_key"], old_cloud.document["secondary_key"] = (
        "fixture-old-api",
        "fixture-old-second",
    )
    new_cloud.document["api_key"], new_cloud.document["secondary_key"] = (
        "  fixture-new-api  ",
        "fixture-old-second",
    )
    if case in {"created_success", "created_not_published"}:
        new_cloud.document["secondary_key"] = "fixture-new-second"
    registry = Registry((local, cloud))
    known_provider_fixtures = (local, cloud, old_cloud, new_cloud)
    current = prepare("configured")
    assert isinstance(current.document, dict)
    current.document["active_provider"] = cloud.name
    current.document["providers"] = {
        local.name: deepcopy(local.document),
        cloud.name: deepcopy(old_cloud.document),
    }
    default_document: dict[str, JsonValue] = {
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
        "providers": {local.name: deepcopy(local.document), cloud.name: deepcopy(cloud.document)},
    }
    defaults = Fixture(default_document, distribution_settings(), None)
    request = deepcopy(current.document)
    request["schema_version"], request["language"] = 999, "Spanish"
    rows = request["providers"]
    assert isinstance(rows, dict)
    row = rows[cloud.name]
    assert isinstance(row, dict)
    row["secondary_key"] = 73  # Nonstring retains this second declared secret, not just api_key.
    if case == "omitted_secret":
        del row["api_key"]
    elif case == "nonstring_secret":
        row["api_key"] = False
    elif case in {"replace_secret", "created_success", "created_not_published"}:
        row["api_key"] = "  fixture-new-api  "
        if case in {"created_success", "created_not_published"}:
            row["secondary_key"] = "fixture-new-second"
    else:
        row["api_key"] = " \t "
    if case == "omitted_provider":
        del rows[cloud.name]
        request["active_provider"] = local.name
    elif case == "invalid_provider":
        rows[cloud.name] = None
    expected = deepcopy(request)
    expected["schema_version"] = 2
    expected_rows = expected["providers"]
    assert isinstance(expected_rows, dict)
    if case not in {"omitted_provider", "invalid_provider"}:
        selected = (
            new_cloud
            if case in {"replace_secret", "created_success", "created_not_published"}
            else cloud
            if absent
            else old_cloud
        )
        expected_rows[cloud.name] = deepcopy(selected.document)
    candidate = Fixture(expected, deepcopy(current.expected), None)
    candidate.expected.language = "Spanish"
    fixtures = (current, defaults, candidate)
    store = CountingStore(tmp_path, "missing" if absent else "existing")
    if not absent:
        if case == "load_error":
            store.write_bytes("config.json", b"{broken")
        else:
            FileStore.write_json(store, "config.json", current.document)
    before = None if absent else store.read_bytes("config.json")
    request_snapshot = deepcopy(request)
    lock = RLock()
    updating = SimulatedUpdate()
    updating.container.fail_result = case == "result_failure"
    saves: list[SimulatedSave] = []
    merges: list[SimulatedMerge] = []
    current_snapshots: list[Configuration] = []

    def update_factory(initial: dict[str, JsonValue]) -> Pipe:
        assert not other_thread_can_acquire(lock)
        updating.container.input = initial
        return updating

    def merge_factory(initial: MergeInput) -> Merge:
        assert not other_thread_can_acquire(lock)
        pipe = SimulatedMerge()
        pipe.container.input = initial
        pipe.container.fail_result = case == "merge_failure"
        merges.append(pipe)
        current_snapshots.append(deepcopy(initial.current))
        return pipe

    def save_factory(initial: JsonValue) -> Save:
        pipe = SimulatedSave()
        pipe.container.input, pipe.container.lock = initial, lock
        if updating.container.stage == "load" and case == "creation_write_failure":
            pipe.container.case = "not_durable"
        elif updating.container.stage == "save":
            if case in {"not_published", "created_not_published"}:
                pipe.container.case = "not_published"
            elif case == "not_durable":
                pipe.container.case = "not_durable"
            elif case == "save_terminal_failure":
                pipe.container.case = "terminal_failure"
        saves.append(pipe)
        return pipe

    def decode_factory(initial: JsonValue) -> Decoder:
        pipe = SimulatedDecode()
        pipe.container.input = initial
        return pipe

    def app_factory(initial: JsonValue) -> ApplicationDecoder:
        fixture = next(item for item in fixtures if item.document == initial)
        pipe = SimulatedApplication()
        pipe.container.input, pipe.container.fixture = initial, fixture
        return pipe

    def provider_factory(initial: ProviderInput) -> ProviderDecoder:
        fixture = next(
            item
            for item in known_provider_fixtures
            if item.name == initial.name
            and (item.document == initial.document or not isinstance(initial.document, dict))
        )
        pipe = SimulatedProvider()
        pipe.container.input = initial
        pipe.container.harness = Harness("configured", {fixture.name: fixture}, events)
        return pipe

    def encoder_factory(initial: Configuration) -> Encoder:
        pipe = SimulatedEncoder()
        pipe.container.input = initial
        return pipe

    def provider_encoder_factory(initial: ProviderRecord) -> ProviderEncoder:
        pipe = SimulatedProviderEncoder()
        pipe.container.input = initial
        return pipe

    from backend_logic.runtime.config.defaults import run as defaults_module
    from backend_logic.runtime.config.load import run as load_module

    monkeypatch.setattr(load_module, "Pipe", SimulatedLoad)
    monkeypatch.setattr(defaults_module, "Pipe", SimulatedDefaults)
    monkeypatch.setattr(Pipe, "get", staticmethod(update_factory))
    monkeypatch.setattr(Merge, "get", staticmethod(merge_factory))
    monkeypatch.setattr(Save, "get", staticmethod(save_factory))
    monkeypatch.setattr(Decoder, "get", staticmethod(decode_factory))
    monkeypatch.setattr(ApplicationDecoder, "get", staticmethod(app_factory))
    monkeypatch.setattr(ProviderDecoder, "get", staticmethod(provider_factory))
    monkeypatch.setattr(Encoder, "get", staticmethod(encoder_factory))
    monkeypatch.setattr(ProviderEncoder, "get", staticmethod(provider_encoder_factory))
    install_application_encoder(monkeypatch)
    success = case in {
        "omitted_secret",
        "blank_secret",
        "nonstring_secret",
        "replace_secret",
        "omitted_provider",
        "created_success",
    }
    if success:
        output = run(request, store=store, registry=registry, lock=lock)
        assert output.configuration.application.language == "Spanish"
        assert output.receipt is saves[-1].container.receipt
        assert output.publication is output.receipt.status is PublicationStatus.DURABLE
        assert (output.creation_receipt is not None) == absent
        if absent:
            assert output.creation_receipt is saves[0].container.receipt
            assert output.creation_receipt is not output.receipt
        secret = output.configuration.providers[cloud.name].secrets[SecretName("api_key")].value
        assert secret == (
            ""
            if case == "omitted_provider"
            else "fixture-new-api"
            if case in {"replace_secret", "created_success"}
            else "fixture-old-api"
        )
    else:
        with pytest.raises(UpdateError) as failure:
            run(request, store=store, registry=registry, lock=lock)
        error = failure.value
        assert error.__cause__ is not None
        assert "fixture-old-api" not in str(error)
        if case in {"load_error", "creation_write_failure"}:
            assert error.stage == "load" and error.completed is None
            assert error.effects.replacement is None and not merges
            if case == "creation_write_failure":
                assert isinstance(error.__cause__, AtomicWriteError)
                assert error.effects.creation is error.__cause__.receipt
                assert error.effects.creation.status is PublicationStatus.PUBLISHED_NOT_DURABLE
        elif case == "merge_failure":
            assert error.stage == "merge" and error.completed == "load"
            assert error.effects.creation is error.effects.replacement is None
        elif case == "result_failure":
            assert error.stage == "result" and error.completed == "save"
            assert error.effects.replacement is saves[-1].container.receipt
        else:
            assert error.stage == "save" and error.completed == "merge"
            if case in {"not_published", "not_durable", "created_not_published"}:
                assert isinstance(error.__cause__, AtomicWriteError)
                assert error.effects.replacement is error.__cause__.receipt
            elif case == "save_terminal_failure":
                assert isinstance(error.__cause__, ConfigResultError)
                assert error.effects.replacement is error.__cause__.receipt
                assert error.effects.replacement is saves[-1].container.receipt
                assert updating.container.saved is None
            else:
                assert isinstance(error.__cause__, ConfigError)
                assert error.effects.replacement is None
            if case in {"created_bad_update", "created_not_published"}:
                assert error.effects.creation is saves[0].container.receipt
                assert error.effects.creation is not None
                assert error.effects.creation.status is PublicationStatus.DURABLE
                if case == "created_not_published":
                    assert error.effects.replacement is not None
                    assert error.effects.replacement.status is PublicationStatus.NOT_PUBLISHED
    assert store.reads == 1 and other_thread_can_acquire(lock)
    assert request == request_snapshot
    for merged, snapshot in zip(merges, current_snapshots, strict=True):
        assert merged.container.input is not None and merged.container.input.current == snapshot
        assert merged.container.document == expected
    writes = sum(saved.container.writes for saved in saves)
    if case in {"created_bad_update", "creation_write_failure"}:
        assert writes == 1
        assert FileStore.read_json(store, "config.json") == default_document
    elif case == "created_not_published":
        assert writes == 2 and store.writes == 1
        assert FileStore.read_json(store, "config.json") == default_document
    elif case == "created_success":
        assert writes == 2 and store.writes == 2
    elif case in {"invalid_provider", "merge_failure", "load_error"}:
        assert writes == 0 and store.read_bytes("config.json") == before
    else:
        assert writes == 1
        if case == "not_published":
            assert store.writes == 0 and store.read_bytes("config.json") == before
    if success or case in {"result_failure", "not_durable", "save_terminal_failure"}:
        assert FileStore.read_json(store, "config.json") == saves[-1].container.document
