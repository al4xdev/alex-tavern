from copy import deepcopy
from typing import Literal, Self

from backend_logic.storage.files import JsonValue

from ..application.contracts import (
    ApplicationSettings,
    AutoEventPolicy,
    AutonomousBeatLimit,
    CompactionPolicy,
    StoryDirection,
)
from ..application.encode import run as encoding
from ..contracts import ConfigError
from ..providers.contracts import ProviderId, ProviderSpec, Registry
from .container import Container
from .contracts import DefaultCandidate


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Registry) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_application(
        self,
        *,
        language: str,
        compaction: CompactionPolicy,
        auto_events: AutoEventPolicy,
        autonomous_burst_max_beats: AutonomousBeatLimit,
        direction: StoryDirection,
    ) -> Self:
        """Construct detached settings from fixed distribution policy, not operational preference.

        These known local literals are not migration defaults for existing documents.
        No adapter or persisted configuration is admitted by this step.
        """
        self.container.application = ApplicationSettings(
            language=language,
            compaction=deepcopy(compaction),
            auto_events=deepcopy(auto_events),
            autonomous_burst_max_beats=autonomous_burst_max_beats,
            direction=deepcopy(direction),
        )
        return self

    def encode_application(self) -> Self:
        if self.container.application is None:
            raise RuntimeError("default encoding requires application policy")
        self.container.fields = encoding.run(self.container.application)
        return self

    def select_active(self, *, name: ProviderId) -> Self:
        """Require snapshot with unique nonempty identities and the selected distribution provider.

        No fallback when absent. This checks membership, not endpoint/secret validity.
        """
        initial = self.container.input
        if initial is None or self.container.fields is None:
            raise RuntimeError("default selection requires registry and encoded application")
        names = tuple(spec.name for spec in initial.entries)
        if any(not identity for identity in names) or len(set(names)) != len(names):
            raise ConfigError("invalid_registry")
        if name not in names:
            raise ConfigError("unknown_provider")
        self.container.active_provider = name
        return self

    def read_provider_default(self, *, spec: ProviderSpec) -> Self:
        if self.container.active_provider is None:
            raise RuntimeError("adapter defaults require selected snapshot")
        self.container.provider_documents[spec.name] = spec.default_document()
        return self

    def materialize(self, *, schema_version: Literal[2]) -> DefaultCandidate:
        """Require fields, active identity and all snapshot default documents; emit detached JSON.

        Raw adapter defaults remain unadmitted. The owner must pass the candidate through
        save/decode before treating it as Configuration or publishing it. No file effects.
        """
        initial = self.container.input
        fields = self.container.fields
        active = self.container.active_provider
        if initial is None or fields is None or active is None:
            raise RuntimeError("default candidate requires complete application and registry")
        names = {spec.name for spec in initial.entries}
        if active not in names or set(self.container.provider_documents) != names:
            raise RuntimeError("default candidate requires all snapshot default documents")
        providers = dict[str, JsonValue](self.container.provider_documents.items())
        return DefaultCandidate(
            {
                "schema_version": schema_version,
                "active_provider": active,
                "language": fields["language"],
                "compaction_keep_recent_turns": fields["compaction_keep_recent_turns"],
                "automatic_compaction_enabled": fields["automatic_compaction_enabled"],
                "automatic_compaction_threshold_percent": fields[
                    "automatic_compaction_threshold_percent"
                ],
                "auto_event_enabled": fields["auto_event_enabled"],
                "auto_event_base_probability": fields["auto_event_base_probability"],
                "auto_event_growth_per_quiet_turn": fields["auto_event_growth_per_quiet_turn"],
                "auto_event_max_probability": fields["auto_event_max_probability"],
                "autonomous_burst_max_beats": fields["autonomous_burst_max_beats"],
                "roteiro_enabled": fields["roteiro_enabled"],
                "character_roteiro_alignment_enabled": fields[
                    "character_roteiro_alignment_enabled"
                ],
                "providers": deepcopy(providers),
            }
        )
