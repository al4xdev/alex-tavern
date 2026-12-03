"""Production projection segment, including the literal-secret rejection policy."""

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Self

import pytest

from backend_logic.runtime.config.contracts import ConfigError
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
from backend_logic.runtime.config.public.provider.pipeline import Pipe
from backend_logic.runtime.config.public.provider.run import run
from backend_logic.storage.files import JsonValue


@dataclass
class Extension:
    """Typed external codec stand-in, not a replacement for any projection method."""

    fields: dict[str, JsonValue] = field(default_factory=dict)
    failure: ValueError | None = None
    calls: int = 0
    thinking_enabled: bool = False

    def encode_fields(self) -> dict[str, JsonValue]:
        self.calls += 1
        if self.failure is not None:
            raise self.failure
        return self.fields

    def snapshot(self) -> Self:
        return deepcopy(self)


def record(extension: Extension) -> ProviderRecord:
    return ProviderRecord(
        name=ProviderId("fixture.cloud"),
        settings=ProviderSettings(
            api_base="https://fixture.invalid/v1",
            model="fixture-model",
            context_max=TokenCount(16384),
            max_tokens_narrator=TokenCount(600),
            max_tokens_character=TokenCount(300),
            narrator_min_words=WordCount(80),
            character_max_sentences=SentenceCount(4),
            summarizer_max_tokens=TokenCount(1200),
            llm_timeout_seconds=TimeoutSeconds(75.5),
        ),
        secrets={SecretName("api_key"): Secret("SYNTHETIC_KEY")},
        extension=extension,
    )


def project_segment(initial: ProviderRecord) -> Pipe:
    return (
        Pipe.get(initial)
        .identify_secrets()
        .encode_common()
        .encode_extension()
        .admit_extension()
        .encode_presence(suffix="_configured")
        .compose()
    )


def test_source_redaction_segment_preserves_fields_and_detaches_nested_values() -> None:
    nested: list[JsonValue] = ["public", {"enabled": False}, None]
    extension = Extension({"metadata": nested, "thinking_enabled": False})
    initial = record(extension)
    initial.secrets[SecretName("empty_key")] = Secret("")
    before = deepcopy(initial)
    pipe = project_segment(initial)
    assert pipe.container.document == {
        "api_base": "https://fixture.invalid/v1",
        "model": "fixture-model",
        "context_max": 16384,
        "max_tokens_narrator": 600,
        "max_tokens_character": 300,
        "narrator_min_words": 80,
        "character_max_sentences": 4,
        "summarizer_max_tokens": 1200,
        "llm_timeout_seconds": 75.5,
        "metadata": ["public", {"enabled": False}, None],
        "thinking_enabled": False,
        "api_key_configured": True,
        "empty_key_configured": False,
    }
    assert initial.settings == before.settings
    assert initial.secrets == before.secrets
    assert extension.calls == 1
    nested.append("later codec mutation")
    assert pipe.container.document["metadata"] == ["public", {"enabled": False}, None]
    assert pipe.container.extension is not None
    pipe.container.extension["metadata"] = "later stage mutation"
    assert pipe.container.document["metadata"] == ["public", {"enabled": False}, None]
    with pytest.raises(RuntimeError, match="verified provider document"):
        pipe.materialize()


def test_secret_alias_exclusion_and_oauth_without_invented_flags() -> None:
    initial = record(Extension())
    initial.secrets = {SecretName("model"): Secret("fixture-model")}
    pipe = project_segment(initial)
    assert pipe.container.document is not None
    assert "model" not in pipe.container.document
    assert pipe.container.document["model_configured"] is True
    assert "api_key_configured" not in pipe.container.document
    initial.secrets = {}
    initial.settings.model = ""
    oauth = project_segment(initial)
    assert oauth.container.presence == {}
    assert oauth.container.document is not None
    assert oauth.container.document["model"] == ""
    assert len(oauth.container.document) == 9


def test_extension_collisions_fail_without_exposing_values() -> None:
    for key in (
        "api_key",
        "api_key_configured",
        "model",
        "context_max",
        "provider",
        "schema_version",
        "active_provider",
        "providers",
        "language",
        "automatic_compaction_enabled",
        "character_roteiro_alignment_enabled",
    ):
        initial = record(Extension({key: "SYNTHETIC_KEY"}))
        pipe = Pipe.get(initial).identify_secrets().encode_common().encode_extension()
        with pytest.raises(ConfigError) as caught:
            pipe.admit_extension()
        assert caught.value.code == "unsafe_public_projection"
        assert caught.value.provider == initial.name
        assert str(caught.value) == "unsafe_public_projection"
        assert pipe.container.extension_admitted is None
        assert pipe.container.document is None


def test_invalid_codec_json_is_rejected_before_presence_or_composition() -> None:
    cycle: list[JsonValue] = []
    cycle.append(cycle)
    for invalid in (float("nan"), float("inf"), float("-inf"), cycle):
        initial = record(Extension({"metadata": invalid}))
        pipe = Pipe.get(initial).identify_secrets().encode_common().encode_extension()
        with pytest.raises(ConfigError, match="unsafe_public_projection"):
            pipe.admit_extension()
        assert pipe.container.extension_admitted is None
        assert pipe.container.presence is None
        assert pipe.container.document is None


def test_shared_json_subtree_is_not_mistaken_for_a_cycle() -> None:
    shared: list[JsonValue] = [0, True, ""]
    pipe = project_segment(record(Extension({"first": shared, "second": shared})))
    assert pipe.container.document is not None
    assert pipe.container.document["first"] == pipe.container.document["second"] == shared
    assert pipe.container.document["first"] is not pipe.container.document["second"]


def test_codec_failure_preserves_cause_but_not_in_public_error_message() -> None:
    failure = ValueError("SYNTHETIC_KEY")
    extension = Extension(failure=failure)
    with pytest.raises(ConfigError) as caught:
        project_segment(record(extension))
    assert caught.value.__cause__ is failure
    assert str(caught.value) == "unsafe_public_projection"
    assert extension.calls == 1


def test_out_of_order_stages_cannot_materialize_success() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError):
        pipe.identify_secrets()
    with pytest.raises(RuntimeError):
        pipe.encode_common()
    with pytest.raises(RuntimeError):
        pipe.encode_extension()
    with pytest.raises(RuntimeError):
        pipe.admit_extension()
    with pytest.raises(RuntimeError):
        pipe.encode_presence(suffix="_configured")
    with pytest.raises(RuntimeError):
        pipe.compose()
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_composition_refuses_mutated_overlapping_slices() -> None:
    pipe = project_segment(record(Extension()))
    assert pipe.container.extension is not None
    pipe.container.extension["model"] = "not allowed"
    with pytest.raises(ConfigError, match="unsafe_public_projection"):
        pipe.compose()
    assert pipe.container.public_admitted is None


def test_real_run_admits_clean_fragment_and_rejects_embedded_secret_text() -> None:
    extension = Extension(fields={"thinking_enabled": True})
    public = run(record(extension))
    assert public["api_key_configured"] is True
    assert extension.calls == 1

    leaks: tuple[JsonValue, ...] = (
        "SYNTHETIC_KEY",
        "Bearer SYNTHETIC_KEY!",
        {"SYNTHETIC_KEY": True},
    )
    for leaked in leaks:
        pipe = project_segment(record(Extension(fields={"note": leaked})))
        with pytest.raises(ConfigError, match="unsafe_public_projection") as caught:
            pipe.verify_public()
        assert "SYNTHETIC_KEY" not in str(caught.value)
        assert pipe.container.public_admitted is None


def test_empty_secret_has_no_text_to_match() -> None:
    initial = record(Extension(fields={"note": ""}))
    initial.secrets[SecretName("api_key")] = Secret("")
    assert run(initial)["api_key_configured"] is False
