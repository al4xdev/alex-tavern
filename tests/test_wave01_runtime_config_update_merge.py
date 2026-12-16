"""Direct merge behavior, with synthetic canonical config and no I/O or admission calls."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Self

import pytest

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
from backend_logic.runtime.config.contracts import Configuration
from backend_logic.runtime.config.providers.contracts import (
    ProviderExtension,
    ProviderId,
    ProviderRecord,
    ProviderSettings,
    Registry,
    Secret,
    SecretName,
    SentenceCount,
    TimeoutSeconds,
    TokenCount,
    WordCount,
)
from backend_logic.runtime.config.update.merge.contracts import Input
from backend_logic.runtime.config.update.merge.pipeline import Pipe
from backend_logic.runtime.config.update.merge.run import run
from backend_logic.storage.files import JsonValue


@dataclass
class Extension:
    thinking_enabled: bool = False

    def encode_fields(self) -> dict[str, JsonValue]:
        raise AssertionError("merge must not encode canonical provider settings")

    def snapshot(self) -> Self:
        raise AssertionError("merge copies the submitted JSON, not canonical extensions")


@dataclass
class Spec:
    name: ProviderId
    secret_fields: tuple[SecretName, ...]
    model_required: bool = True
    requires_secret_when_active: bool = True

    def default_document(self) -> JsonValue:
        raise AssertionError("merge must not supply provider defaults")

    def validate_endpoint(self, api_base: str) -> None:
        raise AssertionError("save owns provider admission")

    def admit_extension(
        self, document: Mapping[str, JsonValue], *, common: ProviderSettings
    ) -> ProviderExtension:
        raise AssertionError("save owns extension admission")


def fixture() -> tuple[Configuration, Registry]:
    application = ApplicationSettings(
        "Portuguese",
        CompactionPolicy(RecentTurnCount(200), False, ThresholdPercent(80)),
        AutoEventPolicy(True, Probability(0.05), Probability(0.12), Probability(0.85)),
        AutonomousBeatLimit(6),
        StoryDirection(False, False),
    )
    cloud = Spec(ProviderId("cloud-fixture"), (SecretName("api_key"), SecretName("second_key")))
    other = Spec(ProviderId("other-fixture"), (SecretName("api_key"),))
    providers: dict[ProviderId, ProviderRecord] = {}
    for spec in (cloud, other):
        providers[spec.name] = ProviderRecord(
            spec.name,
            ProviderSettings(
                "https://synthetic.invalid/v1",
                "old-model",
                TokenCount(4096),
                TokenCount(256),
                TokenCount(128),
                WordCount(40),
                SentenceCount(3),
                TokenCount(512),
                TimeoutSeconds(30),
            ),
            {name: Secret(f"synthetic-{spec.name}-{name}") for name in spec.secret_fields},
            Extension(),
        )
    return Configuration(2, application, cloud.name, providers), Registry((cloud, other))


def test_run_retains_only_declared_secrets_and_detaches_nested_submission() -> None:
    current, registry = fixture()
    submission: dict[str, JsonValue] = {
        "schema_version": 999,
        "language": "Spanish",
        "providers": {
            "cloud-fixture": {
                "model": "new-model",
                "api_key": "  synthetic-replacement  ",
                "second_key": False,
                "extra": {"nested": ["submitted"]},
            },
            "other-fixture": {},
            "unknown-provider": {"api_key": None},
        },
    }
    request_before = deepcopy(submission)
    current_before = deepcopy(current)

    candidate = run(Input(current, submission), registry=registry)

    assert candidate == {
        "schema_version": 2,
        "language": "Spanish",
        "providers": {
            "cloud-fixture": {
                "model": "new-model",
                "api_key": "  synthetic-replacement  ",
                "second_key": "synthetic-cloud-fixture-second_key",
                "extra": {"nested": ["submitted"]},
            },
            "other-fixture": {"api_key": "synthetic-other-fixture-api_key"},
            "unknown-provider": {"api_key": None},
        },
    }
    assert submission == request_before
    assert current == current_before
    rows = candidate["providers"]
    assert isinstance(rows, dict)
    cloud = rows["cloud-fixture"]
    assert isinstance(cloud, dict)
    extra = cloud["extra"]
    assert isinstance(extra, dict)
    nested = extra["nested"]
    assert isinstance(nested, list)
    nested.append("changed-after-merge")
    cloud["second_key"] = "changed-after-merge"
    assert submission == request_before
    assert current == current_before


@pytest.mark.parametrize("secret", [None, False, 0, 3.5, [], {}, "", " \t\n", "\u2003"])
def test_nonstring_or_blank_secret_retains_current_value(secret: JsonValue) -> None:
    current, registry = fixture()
    submission: dict[str, JsonValue] = {"providers": {"cloud-fixture": {"api_key": secret}}}
    candidate = run(Input(current, submission), registry=registry)
    assert candidate == {
        "schema_version": 2,
        "providers": {
            "cloud-fixture": {
                "api_key": "synthetic-cloud-fixture-api_key",
                "second_key": "synthetic-cloud-fixture-second_key",
            }
        },
    }


def test_omitted_secret_preserves_empty_canonical_value_without_fallback() -> None:
    current, registry = fixture()
    current.providers[ProviderId("cloud-fixture")].secrets[SecretName("api_key")].value = ""
    candidate = run(Input(current, {"providers": {"cloud-fixture": {}}}), registry=registry)
    assert candidate == {
        "schema_version": 2,
        "providers": {
            "cloud-fixture": {"api_key": "", "second_key": "synthetic-cloud-fixture-second_key"}
        },
    }


@pytest.mark.parametrize("providers", [None, False, 4, "malformed", [], {}])
def test_missing_or_malformed_provider_map_is_not_repaired(providers: JsonValue) -> None:
    current, registry = fixture()
    submission: dict[str, JsonValue] = {"providers": providers}
    candidate = run(Input(current, submission), registry=registry)
    assert candidate == {"providers": providers, "schema_version": 2}
    assert submission == {"providers": providers}


@pytest.mark.parametrize("row", [None, False, 4, "malformed", []])
def test_malformed_provider_row_is_left_for_save_admission(row: JsonValue) -> None:
    current, registry = fixture()
    candidate = run(Input(current, {"providers": {"cloud-fixture": row}}), registry=registry)
    assert candidate == {"providers": {"cloud-fixture": row}, "schema_version": 2}


@pytest.mark.parametrize("schema", [None, True, "2", -1, 999, [], {}])
def test_server_schema_overrides_every_submitted_schema_shape(schema: JsonValue) -> None:
    current, registry = fixture()
    candidate = run(Input(current, {"schema_version": schema}), registry=registry)
    assert candidate == {"schema_version": 2}


def test_empty_submission_does_not_seed_application_or_provider_settings() -> None:
    current, registry = fixture()
    assert run(Input(current, {}), registry=registry) == {"schema_version": 2}


def test_stage_guards_prevent_incomplete_materialization() -> None:
    current, registry = fixture()
    spec = registry.entries[0]
    empty = Pipe()
    with pytest.raises(RuntimeError, match="requires current config"):
        empty.detach_submission()
    with pytest.raises(RuntimeError, match="requires detached submission"):
        empty.use_server_schema()
    with pytest.raises(RuntimeError, match="require detached submission"):
        empty.preserve_provider_secrets(spec=spec)
    with pytest.raises(RuntimeError, match="requires detached submission"):
        empty.materialize(registry=registry)

    pipe = Pipe.get(Input(current, {})).detach_submission()
    with pytest.raises(RuntimeError, match="require detached submission"):
        pipe.preserve_provider_secrets(spec=spec)
    with pytest.raises(RuntimeError, match="requires detached submission"):
        pipe.materialize(registry=registry)
    pipe.use_server_schema().preserve_provider_secrets(spec=spec)
    with pytest.raises(RuntimeError, match="all registry providers visited"):
        pipe.materialize(registry=registry)
    pipe.preserve_provider_secrets(spec=registry.entries[1])
    assert pipe.materialize(registry=registry) == {"schema_version": 2}
    with pytest.raises(RuntimeError, match="all registry providers visited"):
        pipe.materialize(registry=Registry((spec,)))


def test_detaching_again_invalidates_completed_stages_and_preserves_previous_candidate() -> None:
    current, registry = fixture()
    request: dict[str, JsonValue] = {"language": "English"}
    pipe = Pipe.get(Input(current, request)).detach_submission().use_server_schema()
    for spec in registry.entries:
        pipe.preserve_provider_secrets(spec=spec)
    previous = pipe.materialize(registry=registry)
    request["language"] = "Spanish"
    pipe.detach_submission()
    assert pipe.container.schema_assigned is None
    assert pipe.container.visited == set()
    assert previous == {"language": "English", "schema_version": 2}
    with pytest.raises(RuntimeError, match="requires detached submission"):
        pipe.materialize(registry=registry)


def test_missing_canonical_secret_fails_without_substituting_defaults_or_marking_visited() -> None:
    current, registry = fixture()
    spec = registry.entries[0]
    del current.providers[spec.name].secrets[SecretName("api_key")]
    pipe = Pipe.get(Input(current, {"providers": {spec.name: {}}}))
    pipe.detach_submission().use_server_schema()
    with pytest.raises(RuntimeError, match="current declared secret"):
        pipe.preserve_provider_secrets(spec=spec)
    assert pipe.container.visited == set()


def test_missing_current_provider_fails_for_supplied_object_row() -> None:
    current, registry = fixture()
    spec = registry.entries[0]
    del current.providers[spec.name]
    pipe = Pipe.get(Input(current, {"providers": {spec.name: {}}}))
    pipe.detach_submission().use_server_schema()
    with pytest.raises(RuntimeError, match="current provider from stable registry"):
        pipe.preserve_provider_secrets(spec=spec)
    assert pipe.container.visited == set()
