"""Direct production admission with typed, offline adapter dependencies."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from math import isnan
from typing import Self

import pytest

from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.providers.admit.contracts import Input
from backend_logic.runtime.config.providers.admit.pipeline import Pipe
from backend_logic.runtime.config.providers.admit.run import run
from backend_logic.runtime.config.providers.contracts import (
    ProviderExtension,
    ProviderId,
    ProviderSettings,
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
    collision: str | None = None
    fail_codec: bool = False

    def snapshot(self) -> Self:
        return deepcopy(self)

    def encode_fields(self) -> dict[str, JsonValue]:
        if self.fail_codec:
            raise ValueError("synthetic private codec failure")
        if self.collision is not None:
            return {self.collision: "synthetic-private"}
        return {"thinking_enabled": self.thinking_enabled}


@dataclass
class Spec:
    name: ProviderId = ProviderId("fixture.dynamic")
    model_required: bool = True
    secret_fields: tuple[SecretName, ...] = (SecretName("api_key"), SecretName("other_key"))
    requires_secret_when_active: bool = True
    events: list[str] = field(default_factory=list)
    extension: Extension = field(default_factory=lambda: Extension(False))
    reject_endpoint: bool = False
    reject_extension: bool = False
    seen_document: Mapping[str, JsonValue] | None = None
    seen_common: ProviderSettings | None = None

    def default_document(self) -> JsonValue:
        raise AssertionError("admission must not request defaults")

    def validate_endpoint(self, api_base: str) -> None:
        self.events.append("endpoint")
        assert api_base == "https://fixture.invalid/v1"
        if self.reject_endpoint:
            raise ValueError("synthetic private endpoint failure")

    def admit_extension(
        self, document: Mapping[str, JsonValue], *, common: ProviderSettings
    ) -> ProviderExtension:
        self.events.append("extension")
        self.seen_document = document
        self.seen_common = common
        if self.reject_extension or document.get("thinking_enabled") is not False:
            raise ConfigError("invalid_extension", self.name)
        return self.extension


def document() -> dict[str, JsonValue]:
    return {
        "api_base": "  https://fixture.invalid/v1\n",
        "model": "  fixture-model  ",
        "context_max": 8193,
        "max_tokens_narrator": 1025,
        "max_tokens_character": 257,
        "narrator_min_words": 151,
        "character_max_sentences": 4,
        "summarizer_max_tokens": 513,
        "llm_timeout_seconds": 30.5,
        "thinking_enabled": False,
        "api_key": "  synthetic-key\t",
        "unrelated": {"nested": [1, 2]},
    }


def test_run_admits_fields_and_preserves_detached_ingress() -> None:
    spec = Spec()
    raw = document()
    before = deepcopy(raw)
    result = run(Input(spec.name, raw), spec=spec)
    assert result.name == spec.name
    assert result.settings == ProviderSettings(
        "https://fixture.invalid/v1",
        "fixture-model",
        TokenCount(8193),
        TokenCount(1025),
        TokenCount(257),
        WordCount(151),
        SentenceCount(4),
        TokenCount(513),
        TimeoutSeconds(30.5),
    )
    assert result.extension is spec.extension
    assert result.settings is spec.seen_common
    assert result.secrets[SecretName("api_key")].value == "synthetic-key"
    assert result.secrets[SecretName("other_key")].value == ""
    assert "synthetic-key" not in repr(result)
    assert spec.events == ["endpoint", "extension"]
    assert spec.seen_document == before
    assert spec.seen_document is not raw
    assert spec.seen_document is not None
    assert spec.seen_document["unrelated"] is not raw["unrelated"]
    assert raw == before


def test_oauth_missing_model_and_empty_secret_set_are_admitted() -> None:
    spec = Spec(model_required=False, secret_fields=(), requires_secret_when_active=False)
    raw = document()
    del raw["model"]
    result = run(Input(spec.name, raw), spec=spec)
    assert result.settings.model == ""
    assert result.secrets == {}


def test_declared_common_text_secret_alias_keeps_matching_normalized_value() -> None:
    spec = Spec(secret_fields=(SecretName("model"),))
    result = run(Input(spec.name, document()), spec=spec)
    assert result.secrets[SecretName("model")].value == result.settings.model


@pytest.mark.parametrize("raw", [None, True, 12, "synthetic-private", []])
def test_nonobjects_fail_before_adapter(raw: JsonValue) -> None:
    spec = Spec()
    with pytest.raises(ConfigError, match=r"^providers\.fixture\.dynamic\b"):
        run(Input(spec.name, raw), spec=spec)
    assert spec.events == []


def test_identity_mismatch_fails_before_adapter() -> None:
    spec = Spec()
    with pytest.raises(ConfigError) as failure:
        run(Input(ProviderId("another"), document()), spec=spec)
    assert failure.value.provider == ProviderId("another")
    assert failure.value.code == "invalid_provider"
    assert spec.events == []


@pytest.mark.parametrize(
    "name",
    [
        "context_max",
        "max_tokens_narrator",
        "max_tokens_character",
        "narrator_min_words",
        "character_max_sentences",
        "summarizer_max_tokens",
    ],
)
@pytest.mark.parametrize("value", [None, True, False, 0, -1, 1.5, "4"])
def test_counts_require_positive_nonboolean_integers(name: str, value: JsonValue) -> None:
    spec = Spec()
    raw = document()
    raw[name] = value
    with pytest.raises(ConfigError, match=r"^providers\.fixture\.dynamic\b"):
        run(Input(spec.name, raw), spec=spec)
    assert spec.events == []


@pytest.mark.parametrize("name", ["api_base", "model"])
@pytest.mark.parametrize("value", [None, 2, True, "", " \n"])
def test_required_strings_reject_invalid_values(name: str, value: JsonValue) -> None:
    spec = Spec()
    raw = document()
    raw[name] = value
    with pytest.raises(ConfigError, match=r"^providers\.fixture\.dynamic\b"):
        run(Input(spec.name, raw), spec=spec)


@pytest.mark.parametrize("value", [None, True, False, 0, -1, "30"])
def test_timeout_rejects_nonpositive_or_nonnumeric_values(value: JsonValue) -> None:
    spec = Spec()
    raw = document()
    raw["llm_timeout_seconds"] = value
    with pytest.raises(ConfigError, match=r"^providers\.fixture\.dynamic\b"):
        run(Input(spec.name, raw), spec=spec)


@pytest.mark.parametrize("value", [1, 0.25, float("inf"), float("nan")])
def test_timeout_matches_source_numeric_policy(value: float) -> None:
    # The original <= 0 check accepts nonfinite floats. Tightening it needs a decision.
    spec = Spec()
    raw = document()
    raw["llm_timeout_seconds"] = value
    result = run(Input(spec.name, raw), spec=spec)
    timeout = result.settings.llm_timeout_seconds
    assert isnan(timeout) if isnan(value) else timeout == value


@pytest.mark.parametrize("name", ["api_base", "model", "context_max", "llm_timeout_seconds"])
def test_required_fields_have_no_admission_defaults(name: str) -> None:
    spec = Spec()
    raw = document()
    del raw[name]
    with pytest.raises(ConfigError, match=r"^providers\.fixture\.dynamic\b"):
        run(Input(spec.name, raw), spec=spec)


def test_optional_model_still_requires_string() -> None:
    spec = Spec(model_required=False)
    raw = document()
    raw["model"] = None
    with pytest.raises(ConfigError, match=r"^providers\.fixture\.dynamic\b"):
        run(Input(spec.name, raw), spec=spec)


def test_endpoint_failure_blocks_extension_and_preserves_private_cause() -> None:
    spec = Spec(reject_endpoint=True)
    with pytest.raises(ConfigError) as failure:
        run(Input(spec.name, document()), spec=spec)
    assert failure.value.code == "endpoint_rejected"
    assert str(failure.value).startswith("providers.fixture.dynamic.api_base rejected: ")
    assert isinstance(failure.value.__cause__, ValueError)
    assert spec.events == ["endpoint"]


def test_adapter_constraint_rejection_propagates_without_materialization() -> None:
    spec = Spec(reject_extension=True)
    with pytest.raises(ConfigError, match="^invalid_extension$"):
        run(Input(spec.name, document()), spec=spec)
    assert spec.events == ["endpoint", "extension"]


@pytest.mark.parametrize(
    "name",
    [
        "api_base",
        "model",
        "context_max",
        "max_tokens_narrator",
        "max_tokens_character",
        "narrator_min_words",
        "character_max_sentences",
        "summarizer_max_tokens",
        "llm_timeout_seconds",
        "schema_version",
        "active_provider",
        "providers",
        "provider",
        "language",
        "compaction_keep_recent_turns",
        "automatic_compaction_enabled",
        "automatic_compaction_threshold_percent",
        "auto_event_enabled",
        "auto_event_base_probability",
        "auto_event_growth_per_quiet_turn",
        "auto_event_max_probability",
        "autonomous_burst_max_beats",
        "roteiro_enabled",
        "character_roteiro_alignment_enabled",
        "api_key",
        "other_key",
    ],
)
def test_extension_cannot_shadow_reserved_fields_or_secrets(name: str) -> None:
    spec = Spec(extension=Extension(False, collision=name))
    with pytest.raises(ConfigError, match="^invalid_extension$"):
        run(Input(spec.name, document()), spec=spec)


def test_codec_failure_does_not_echo_private_diagnostic() -> None:
    spec = Spec(extension=Extension(False, fail_codec=True))
    with pytest.raises(ConfigError) as failure:
        run(Input(spec.name, document()), spec=spec)
    assert str(failure.value) == "invalid_extension"
    assert isinstance(failure.value.__cause__, ValueError)


@pytest.mark.parametrize("value", [None, 12, False, [], {}])
def test_invalid_secret_never_yields_partial_secret_map(value: JsonValue) -> None:
    spec = Spec()
    raw = document()
    raw["other_key"] = value
    pipe = Pipe.get(Input(spec.name, raw))
    pipe.require_object(spec=spec).read_common(model_required=True).validate_endpoint(spec=spec)
    pipe.admit_extension(spec=spec).confirm_extension(secret_fields=spec.secret_fields)
    with pytest.raises(ConfigError, match=r"^providers\.fixture\.dynamic\.\w+ must be a string$"):
        pipe.read_secrets(fields=spec.secret_fields)
    assert pipe.container.secrets is None
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_empty_secret_is_valid_here_activation_is_parent_owned() -> None:
    spec = Spec()
    raw = document()
    raw["api_key"] = " \t "
    result = run(Input(spec.name, raw), spec=spec)
    assert result.secrets[SecretName("api_key")].value == ""


def test_each_stage_requires_its_declared_prerequisites() -> None:
    spec = Spec()
    pipe = Pipe()
    with pytest.raises(RuntimeError):
        pipe.require_object(spec=spec)
    with pytest.raises(RuntimeError):
        pipe.read_common(model_required=True)
    with pytest.raises(RuntimeError):
        pipe.confirm_extension(secret_fields=())
    with pytest.raises(RuntimeError):
        pipe.read_secrets(fields=())
    with pytest.raises(RuntimeError):
        pipe.materialize()
    pipe = Pipe.get(Input(spec.name, document()))
    pipe.require_object(spec=spec).read_common(model_required=True)
    with pytest.raises(RuntimeError):
        pipe.admit_extension(spec=spec)
    with pytest.raises(RuntimeError):
        pipe.materialize()
    pipe.validate_endpoint(spec=spec).admit_extension(spec=spec)
    with pytest.raises(RuntimeError):
        pipe.read_secrets(fields=())
    pipe.confirm_extension(secret_fields=())
    with pytest.raises(RuntimeError):
        pipe.materialize()
    pipe.read_secrets(fields=())
    assert pipe.materialize().secrets == {}
