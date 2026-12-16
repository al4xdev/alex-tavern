from math import isfinite
from typing import Self

from backend_logic.storage.files import JsonValue

from ...contracts import ConfigError
from ...providers.contracts import ProviderRecord
from .container import Container
from .contracts import PrivateProviderDocument


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: ProviderRecord) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def encode_common(self) -> Self:
        """Encode nine explicit common fields into detached JSON; no asdict/private object dump."""
        if self.container.input is None:
            raise RuntimeError("private common encoding requires admitted provider record")
        settings = self.container.input.settings
        self.container.common = {
            "api_base": settings.api_base,
            "model": settings.model,
            "context_max": settings.context_max,
            "max_tokens_narrator": settings.max_tokens_narrator,
            "max_tokens_character": settings.max_tokens_character,
            "narrator_min_words": settings.narrator_min_words,
            "character_max_sentences": settings.character_max_sentences,
            "summarizer_max_tokens": settings.summarizer_max_tokens,
            "llm_timeout_seconds": settings.llm_timeout_seconds,
        }
        return self

    def encode_extension(self) -> Self:
        if self.container.input is None or self.container.common is None:
            raise RuntimeError("private extension requires record and encoded common fields")
        try:
            self.container.extension = self.container.input.extension.encode_fields()
        except Exception as error:
            raise ConfigError("invalid_extension", self.container.input.name) from error
        return self

    def admit_extension(self) -> Self:
        """Check JSON structure and no common/config/declared-secret collision before merge.

        Do not assume a mutable codec still meets its admission contract. Its output
        is an external serialization boundary, not an alternative domain state bag.
        """
        if (
            self.container.input is None
            or self.container.common is None
            or self.container.extension is None
        ):
            raise RuntimeError("private extension admission requires record/common/extension")
        reserved = (
            set(self.container.common)
            | set(self.container.input.secrets)
            | {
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
            }
        )
        try:
            extension = _copy_json(self.container.extension, set())
            if not isinstance(extension, dict) or reserved.intersection(extension):
                raise ValueError("invalid extension fields")
        except (ValueError, RecursionError) as error:
            raise ConfigError("invalid_extension", self.container.input.name) from error
        self.container.extension = extension
        self.container.extension_admitted = True
        return self

    def encode_secrets(self) -> Self:
        """Require common and admitted extension; combine with declared private secret strings.

        Preserve even empty values; never replace with *_configured flags. A secret
        alias of a common textual field must equal its admitted common value, else
        ConfigError(invalid_provider); do not silently overwrite inconsistent records.
        Final document is detached and server-only. Never log contents.
        """
        if (
            self.container.input is None
            or self.container.common is None
            or self.container.extension is None
            or self.container.extension_admitted is not True
        ):
            raise RuntimeError("private secret encoding requires admitted common/extension fields")
        document = {**self.container.common, **self.container.extension}
        for name, secret in self.container.input.secrets.items():
            if name in document and (
                not isinstance(document[name], str) or document[name] != secret.value
            ):
                raise ConfigError("invalid_provider", self.container.input.name)
            document[name] = secret.value
        detached = _copy_json(document, set())
        if not isinstance(detached, dict):
            raise RuntimeError("private provider encoding requires an object")
        self.container.document = detached
        return self

    def materialize(self) -> PrivateProviderDocument:
        """Require completed document after secret encoding; no publication implied."""
        if self.container.document is None:
            raise RuntimeError("private provider output requires completed secret encoding")
        return PrivateProviderDocument(self.container.document)


def _copy_json(value: JsonValue, ancestors: set[int]) -> JsonValue:
    """Detach the codec boundary, rejecting cycles but allowing shared sibling values."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not isfinite(value):
            raise ValueError("nonfinite JSON number")
        return value
    if not isinstance(value, (list, dict)):
        raise ValueError("invalid JSON value")
    identity = id(value)
    if identity in ancestors:
        raise ValueError("cyclic JSON value")
    ancestors.add(identity)
    try:
        if isinstance(value, list):
            return [_copy_json(item, ancestors) for item in value]
        copied: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("invalid JSON key")
            copied[key] = _copy_json(item, ancestors)
        return copied
    finally:
        ancestors.remove(identity)
