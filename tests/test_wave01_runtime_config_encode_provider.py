"""Private provider codec behavior using only synthetic adapter boundaries."""

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Self

import pytest

from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.encode.provider.pipeline import Pipe
from backend_logic.runtime.config.encode.provider.run import run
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
class Codec:
    fields: dict[str, JsonValue] = field(default_factory=dict)
    thinking_enabled: bool = False
    error: ValueError | None = None
    calls: int = 0

    def snapshot(self) -> Self:
        return deepcopy(self)

    def encode_fields(self) -> dict[str, JsonValue]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.fields


def record(codec: Codec) -> ProviderRecord:
    return ProviderRecord(
        name=ProviderId("synthetic"),
        settings=ProviderSettings(
            api_base="https://provider.invalid/v1",
            model="fixture-model",
            context_max=TokenCount(16000),
            max_tokens_narrator=TokenCount(1200),
            max_tokens_character=TokenCount(300),
            narrator_min_words=WordCount(125),
            character_max_sentences=SentenceCount(4),
            summarizer_max_tokens=TokenCount(900),
            llm_timeout_seconds=TimeoutSeconds(12.5),
        ),
        secrets={
            SecretName("api_key"): Secret("synthetic-secret"),
            SecretName("second"): Secret(""),
        },
        extension=codec,
    )


def test_private_run_preserves_all_values_and_never_adds_presence_flags() -> None:
    codec = Codec({"thinking_enabled": False, "optional": None})
    initial = record(codec)
    assert run(initial) == {
        "api_base": "https://provider.invalid/v1",
        "model": "fixture-model",
        "context_max": 16000,
        "max_tokens_narrator": 1200,
        "max_tokens_character": 300,
        "narrator_min_words": 125,
        "character_max_sentences": 4,
        "summarizer_max_tokens": 900,
        "llm_timeout_seconds": 12.5,
        "thinking_enabled": False,
        "optional": None,
        "api_key": "synthetic-secret",
        "second": "",
    }
    assert codec.calls == 1


def test_oauth_empty_model_and_no_secrets_are_not_defaulted() -> None:
    initial = record(Codec())
    initial.settings.model = ""
    initial.secrets.clear()
    document = run(initial)
    assert document["model"] == ""
    assert len(document) == 9
    assert "api_key_configured" not in document


def test_document_detaches_nested_codec_values_and_common_fields() -> None:
    nested: list[JsonValue] = [None, True, 7, 1.5, "Português", {"key": "value"}]
    codec = Codec({"left": nested, "right": nested})
    initial = record(codec)
    document = run(initial)
    nested.append("later")
    initial.settings.model = "changed"
    initial.secrets[SecretName("api_key")].value = "changed"
    assert document["model"] == "fixture-model"
    assert document["api_key"] == "synthetic-secret"
    left = document["left"]
    right = document["right"]
    assert isinstance(left, list) and isinstance(right, list)
    assert left == right == [None, True, 7, 1.5, "Português", {"key": "value"}]
    left.append("output-only")
    assert "output-only" not in right
    assert "output-only" not in nested


def test_extension_collisions_abort_without_overwrite_or_secret_output() -> None:
    for key in (
        "model",
        "api_key",
        "schema_version",
        "active_provider",
        "providers",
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
    ):
        initial = record(Codec({key: "collision"}))
        pipe = Pipe.get(initial).encode_common().encode_extension()
        with pytest.raises(ConfigError) as caught:
            pipe.admit_extension()
        assert caught.value.code == "invalid_extension"
        assert caught.value.provider == initial.name
        assert pipe.container.extension_admitted is None
        assert pipe.container.document is None


def test_nonfinite_and_cyclic_extension_json_is_rejected() -> None:
    cycle: list[JsonValue] = []
    cycle.append(cycle)
    object_cycle: dict[str, JsonValue] = {}
    object_cycle["self"] = object_cycle
    invalid: tuple[JsonValue, ...] = (
        float("nan"),
        float("inf"),
        -float("inf"),
        cycle,
        object_cycle,
    )
    for value in invalid:
        with pytest.raises(ConfigError) as caught:
            run(record(Codec({"nested": value})))
        assert caught.value.code == "invalid_extension"
        assert str(caught.value) == "invalid_extension"


def test_common_secret_alias_requires_matching_text() -> None:
    for name in ("model", "api_base"):
        initial = record(Codec())
        text = initial.settings.model if name == "model" else initial.settings.api_base
        initial.secrets[SecretName(name)] = Secret(text)
        assert run(initial)[name] == text
        initial.secrets[SecretName(name)].value = "inconsistent"
        with pytest.raises(ConfigError) as caught:
            run(initial)
        assert caught.value.code == "invalid_provider"
    initial = record(Codec())
    initial.secrets[SecretName("context_max")] = Secret("16000")
    with pytest.raises(ConfigError, match="invalid_provider"):
        run(initial)


def test_codec_error_preserves_private_cause_and_does_not_retry() -> None:
    cause = ValueError("synthetic-private-diagnostic")
    codec = Codec(error=cause)
    with pytest.raises(ConfigError) as caught:
        run(record(codec))
    assert str(caught.value) == "invalid_extension"
    assert caught.value.__cause__ is cause
    assert codec.calls == 1


def test_incomplete_stages_fail_explicitly_and_terminal_does_not_reencode() -> None:
    empty = Pipe()
    with pytest.raises(RuntimeError):
        empty.encode_common()
    with pytest.raises(RuntimeError):
        empty.encode_extension()
    with pytest.raises(RuntimeError):
        empty.admit_extension()
    with pytest.raises(RuntimeError):
        empty.encode_secrets()
    with pytest.raises(RuntimeError):
        empty.materialize()
    codec = Codec()
    pipe = Pipe.get(record(codec)).encode_common().encode_extension()
    with pytest.raises(RuntimeError):
        pipe.encode_secrets()
    pipe.admit_extension().encode_secrets()
    first = pipe.materialize()
    assert pipe.materialize() is first
    assert codec.calls == 1
