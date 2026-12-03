from math import isfinite
from typing import Literal, Self

from backend_logic.storage.files import JsonValue

from ...contracts import ConfigError
from ...providers.contracts import ProviderRecord
from ..scan import exposes
from .container import Container
from .contracts import PublicProviderDocument


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: ProviderRecord) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def identify_secrets(self) -> Self:
        """Require admitted record; set declared names from secrets map, including empty secrets.

        Names, not merely nonempty values, govern exclusion. Do not expose repr/asdict.
        """
        if self.container.input is None:
            raise RuntimeError("secret identities require admitted provider record")
        self.container.secret_names = tuple(self.container.input.secrets)
        return self

    def encode_common(self) -> Self:
        """Require secret_names; explicitly serialize nine common fields, skipping secret aliases.

        A declared secret may share a textual common name such as model/api_base: it
        remains excluded even if also present in settings. No generic record serializer.
        """
        if self.container.input is None or self.container.secret_names is None:
            raise RuntimeError("common encoding requires admitted record and secret identities")
        settings = self.container.input.settings
        common: dict[str, JsonValue] = {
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
        self.container.common = {
            key: value for key, value in common.items() if key not in self.container.secret_names
        }
        return self

    def encode_extension(self) -> Self:
        if self.container.input is None or self.container.secret_names is None:
            raise RuntimeError("extension encoding requires admitted record and secret identities")
        try:
            self.container.extension = self.container.input.extension.encode_fields()
        except Exception as error:
            raise ConfigError("unsafe_public_projection", self.container.input.name) from error
        return self

    def admit_extension(self) -> Self:
        """Require extension JSON; reject common/config/secret/presence-name collisions.

        Recheck at projection: a mutable adapter codec is not guaranteed unchanged
        since config admission. Reject non-JSON values; do not silently merge overrides.
        Failure is ConfigError(unsafe_public_projection), without leaking payloads.
        """
        if (
            self.container.input is None
            or self.container.secret_names is None
            or self.container.extension is None
        ):
            raise RuntimeError("extension admission requires encoded values and secret identities")
        reserved = {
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
        }
        reserved.update(self.container.secret_names)
        reserved.update(f"{name}_configured" for name in self.container.secret_names)
        self.container.extension_admitted = None
        try:
            extension = _copy_document(self.container.extension)
        except (TypeError, ValueError, RecursionError) as error:
            raise ConfigError("unsafe_public_projection", self.container.input.name) from error
        if reserved.intersection(extension):
            raise ConfigError("unsafe_public_projection", self.container.input.name)
        self.container.extension = extension
        self.container.extension_admitted = True
        return self

    def encode_presence(self, *, suffix: Literal["_configured"]) -> Self:
        """Require admitted extension; produce declared name+suffix -> bool(nonempty secret).

        Include False for empty secrets. Do not resolve live OAuth grants, invent an
        api_key_configured flag for OAuth or claim that a configured key is authenticated.
        """
        if (
            self.container.input is None
            or self.container.secret_names is None
            or self.container.extension_admitted is not True
        ):
            raise RuntimeError("presence requires admitted extension and secret identities")
        self.container.presence = {
            f"{name}{suffix}": bool(self.container.input.secrets[name].value)
            for name in self.container.secret_names
        }
        return self

    def compose(self) -> Self:
        """Require common/extension/presence; combine detached JSON objects with disjoint keys."""
        if (
            self.container.input is None
            or self.container.common is None
            or self.container.extension is None
            or self.container.extension_admitted is not True
            or self.container.presence is None
        ):
            raise RuntimeError("composition requires common, admitted extension and presence")
        common, extension, presence = (
            self.container.common,
            self.container.extension,
            self.container.presence,
        )
        if (
            common.keys() & extension.keys()
            or common.keys() & presence.keys()
            or extension.keys() & presence.keys()
        ):
            raise ConfigError("unsafe_public_projection", self.container.input.name)
        try:
            self.container.document = _copy_document({**common, **extension, **presence})
        except (TypeError, ValueError, RecursionError) as error:
            raise ConfigError("unsafe_public_projection", self.container.input.name) from error
        self.container.public_admitted = None
        return self

    def verify_public(self) -> Self:
        """Require document; exclude secret names and known nonempty secret text from output.

        Conservative check includes nested strings/keys and embedded literal secret
        text, not just top-level key names. Reject, never silently rewrite metadata.
        This may reject coincidental public text. It is not protection from arbitrary
        encodings or malicious trusted plugins; review concrete codecs too.
        Set public_admitted only after successful checks; no raw payload in errors.
        Implemented by owner-wave decision (literal rejection, see public/scan.py).
        """
        record, document = self.container.input, self.container.document
        if record is None or document is None or self.container.secret_names is None:
            raise RuntimeError("public verification requires composed document and identities")
        self.container.public_admitted = None
        if exposes(
            document,
            secret_names=frozenset(self.container.secret_names),
            secret_texts=frozenset(
                secret.value for secret in record.secrets.values() if secret.value
            ),
        ):
            raise ConfigError("unsafe_public_projection", record.name)
        self.container.public_admitted = True
        return self

    def materialize(self) -> PublicProviderDocument:
        """Require public_admitted and detached document; never return the input or codec object."""
        if self.container.public_admitted is not True or self.container.document is None:
            raise RuntimeError("public output requires verified provider document")
        return PublicProviderDocument(_copy_document(self.container.document))


def _copy_document(document: dict[str, JsonValue]) -> dict[str, JsonValue]:
    copied = _copy_json(document, ())
    if not isinstance(copied, dict):
        raise TypeError("provider document must be a JSON object")
    return copied


def _copy_json(value: JsonValue, ancestors: tuple[int, ...]) -> JsonValue:
    """Validate the mutable codec boundary while detaching nested JSON containers."""
    if value is None or type(value) in (bool, int, str):
        return value
    if isinstance(value, float):
        if not isfinite(value):
            raise ValueError("provider JSON numbers must be finite")
        return value
    if id(value) in ancestors:
        raise ValueError("provider JSON must not contain cycles")
    if isinstance(value, list):
        return [_copy_json(item, (*ancestors, id(value))) for item in value]
    if isinstance(value, dict):
        result: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("provider JSON object keys must be strings")
            result[key] = _copy_json(item, (*ancestors, id(value)))
        return result
    raise TypeError("provider extension must contain only JSON values")
