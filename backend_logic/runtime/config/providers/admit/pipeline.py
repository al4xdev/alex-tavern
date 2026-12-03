from copy import deepcopy
from typing import Self

from backend_logic.storage.files import JsonValue

from ...contracts import ConfigError
from ..contracts import (
    ProviderId,
    ProviderRecord,
    ProviderSettings,
    ProviderSpec,
    Secret,
    SecretName,
    SentenceCount,
    TimeoutSeconds,
    TokenCount,
    WordCount,
)
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def require_object(self, *, spec: ProviderSpec) -> Self:
        """Require input.name==spec.name and external object; retain detached ingress document."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("provider admission requires input")
        if initial.name != spec.name or not isinstance(initial.document, dict):
            raise ConfigError(
                "invalid_provider", initial.name, f"providers.{initial.name} must be an object"
            )
        self.container.document = deepcopy(initial.document)
        return self

    def read_common(self, *, model_required: bool) -> Self:
        """Admit all nine common fields into ProviderSettings, NOT an admitted endpoint yet.

        api_base required nonblank string; model defaults empty, allowed only when not
        required. Strip both. Token/word/sentence counts are required positive ints,
        excluding bool. Timeout is required positive numeric, excluding bool. Do not
        treat budget/pacing fields as secrets, force settings or arbitrary JSON extras.
        Invalid input raises ConfigError without echoing submitted values.
        """
        document = self.container.document
        initial = self.container.input
        if document is None or initial is None:
            raise RuntimeError("common fields require provider object")
        api_base = document.get("api_base")
        model = document.get("model", "")
        name = initial.name
        if not isinstance(api_base, str) or not api_base.strip():
            raise ConfigError(
                "invalid_provider", name, f"providers.{name}.api_base must be a string"
            )
        if not isinstance(model, str) or (model_required and not model.strip()):
            raise ConfigError("invalid_provider", name, f"providers.{name}.model must be a string")
        # Source field order, so the first reported error matches src/config.py.
        context_max = _positive_integer(document, "context_max", name)
        max_tokens_narrator = _positive_integer(document, "max_tokens_narrator", name)
        max_tokens_character = _positive_integer(document, "max_tokens_character", name)
        narrator_min_words = _positive_integer(document, "narrator_min_words", name)
        character_max_sentences = _positive_integer(document, "character_max_sentences", name)
        summarizer_max_tokens = _positive_integer(document, "summarizer_max_tokens", name)
        timeout = document.get("llm_timeout_seconds")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ConfigError(
                "invalid_provider",
                name,
                f"providers.{name}.llm_timeout_seconds must be a positive number",
            )
        self.container.settings = ProviderSettings(
            api_base=api_base.strip(),
            model=model.strip(),
            context_max=TokenCount(context_max),
            max_tokens_narrator=TokenCount(max_tokens_narrator),
            max_tokens_character=TokenCount(max_tokens_character),
            narrator_min_words=WordCount(narrator_min_words),
            character_max_sentences=SentenceCount(character_max_sentences),
            summarizer_max_tokens=TokenCount(summarizer_max_tokens),
            llm_timeout_seconds=TimeoutSeconds(float(timeout)),
        )
        return self

    def validate_endpoint(self, *, spec: ProviderSpec) -> Self:
        if self.container.settings is None or self.container.input is None:
            raise RuntimeError("endpoint policy requires parsed common fields")
        try:
            spec.validate_endpoint(self.container.settings.api_base)
        except ValueError as error:
            name = self.container.input.name
            raise ConfigError(
                "endpoint_rejected", name, f"providers.{name}.api_base rejected: {error}"
            ) from error
        self.container.endpoint_admitted = True
        return self

    def admit_extension(self, *, spec: ProviderSpec) -> Self:
        if self.container.endpoint_admitted is not True or self.container.settings is None:
            raise RuntimeError("adapter extension requires admitted endpoint")
        if self.container.document is None:
            raise RuntimeError("adapter extension requires ingress document")
        self.container.extension = spec.admit_extension(
            self.container.document, common=self.container.settings
        )
        return self

    def confirm_extension(self, *, secret_fields: tuple[SecretName, ...]) -> Self:
        """Require returned typed extension; check serialization does not shadow reserved fields.

        Common fields/config ownership and declared secret names cannot be exported as
        extension fields. Adapter constraints on common values belong in admit_extension,
        not in an overriding JSON merge. Set extension_admitted only after checks.
        """
        if (
            self.container.input is None
            or self.container.settings is None
            or self.container.endpoint_admitted is not True
            or self.container.extension is None
        ):
            raise RuntimeError(
                "extension confirmation requires admitted endpoint and adapter result"
            )
        try:
            fields = self.container.extension.encode_fields()
        except Exception as error:
            raise ConfigError("invalid_extension", self.container.input.name) from error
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
        if reserved.intersection(fields) or set(secret_fields).intersection(fields):
            raise ConfigError("invalid_extension", self.container.input.name)
        self.container.extension_admitted = True
        return self

    def read_secrets(self, *, fields: tuple[SecretName, ...]) -> Self:
        """Require endpoint/extension admission; read declared secrets as strings, strip them.

        Missing secret defaults empty; wrong type is invalid_secret. Ignore unrelated
        submitted fields. No OAuth grants here, no secret activation check yet. No logging.
        """
        if (
            self.container.input is None
            or self.container.document is None
            or self.container.endpoint_admitted is not True
            or self.container.extension_admitted is not True
        ):
            raise RuntimeError("secret admission requires admitted endpoint and extension")
        secrets: dict[SecretName, Secret] = {}
        for name in fields:
            value = self.container.document.get(name, "")
            if not isinstance(value, str):
                provider = self.container.input.name
                raise ConfigError(
                    "invalid_secret", provider, f"providers.{provider}.{name} must be a string"
                )
            secrets[name] = Secret(value.strip())
        self.container.secrets = secrets
        return self

    def materialize(self) -> ProviderRecord:
        """Require input, common fields and completed endpoint/extension/secret admission."""
        if (
            self.container.input is None
            or self.container.settings is None
            or self.container.endpoint_admitted is not True
            or self.container.extension is None
            or self.container.extension_admitted is not True
            or self.container.secrets is None
        ):
            raise RuntimeError("provider output requires completed admission")
        return ProviderRecord(
            self.container.input.name,
            self.container.settings,
            self.container.secrets,
            self.container.extension,
        )


def _positive_integer(document: dict[str, JsonValue], key: str, provider: ProviderId) -> int:
    value = document.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(
            "invalid_provider", provider, f"providers.{provider}.{key} must be a positive integer"
        )
    return value
