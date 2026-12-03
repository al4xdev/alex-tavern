"""Known provider fields are records; adapter-owned extensions cross explicit typed ports."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import NewType, Protocol, Self

from backend_logic.storage.files import JsonValue

ProviderId = NewType("ProviderId", str)
SecretName = NewType("SecretName", str)
TokenCount = NewType("TokenCount", int)
WordCount = NewType("WordCount", int)
SentenceCount = NewType("SentenceCount", int)
TimeoutSeconds = NewType("TimeoutSeconds", float)


@dataclass
class ProviderSettings:
    api_base: str
    model: str
    context_max: TokenCount
    max_tokens_narrator: TokenCount
    max_tokens_character: TokenCount
    narrator_min_words: WordCount
    character_max_sentences: SentenceCount
    summarizer_max_tokens: TokenCount
    llm_timeout_seconds: TimeoutSeconds


@dataclass
class Secret:
    value: str = field(repr=False)


class ProviderExtension(Protocol):
    """The adapter owns a concrete typed extension record, not a core JSON state bag.

    All current adapters expose thinking policy. Other provider-specific fields stay
    in their owning typed implementation. encode_fields is an EXTERNAL serialization
    boundary, not a way for core to inspect unknown domain fields. No secrets or
    reserved common/config fields may be exported here.
    """

    @property
    def thinking_enabled(self) -> bool: ...

    def encode_fields(self) -> dict[str, JsonValue]: ...

    def snapshot(self) -> Self:
        """Return independently owned typed settings, preserving every configured value.

        No mutation of source, credential/network/file access, defaulting, validation
        round-trip or JSON intermediate. The adapter owns copying its concrete state;
        core cannot safely assume arbitrary implementations support generic deepcopy.
        This structural port does not prove isolation or enforce a plugin sandbox.
        """
        ...


class ProviderSpec(Protocol):
    """Config-only adapter port supplied by the boot owner's registry snapshot.

    No credential resolution, model calls, DNS/network or runtime config access.
    defaults is an external adapter document, admitted through the SAME child as
    submitted data. admit_extension validates adapter-owned fixed constraints,
    including constraints on common fields, without changing the admitted common data.
    Concrete extension types and their codecs remain the adapter's responsibility.
    """

    @property
    def name(self) -> ProviderId: ...

    @property
    def model_required(self) -> bool: ...

    @property
    def secret_fields(self) -> tuple[SecretName, ...]: ...

    @property
    def requires_secret_when_active(self) -> bool: ...

    def default_document(self) -> JsonValue: ...

    def validate_endpoint(self, api_base: str) -> None: ...

    def admit_extension(
        self, document: Mapping[str, JsonValue], *, common: ProviderSettings
    ) -> ProviderExtension: ...


@dataclass
class Registry:
    """One explicit boot snapshot; decoding checks unique nonempty identities.

    The runtime owner must keep adapter identities/policies stable for the entire
    operation. Tuple membership does not freeze mutable objects or enforce a lock.
    """

    entries: tuple[ProviderSpec, ...]


@dataclass
class ProviderRecord:
    name: ProviderId
    settings: ProviderSettings
    secrets: dict[SecretName, Secret] = field(repr=False)
    extension: ProviderExtension = field(repr=False)
