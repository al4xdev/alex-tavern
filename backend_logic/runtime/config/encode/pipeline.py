from copy import deepcopy
from typing import Self

from backend_logic.storage.files import JsonValue

from ..application.encode import run as application
from ..contracts import ConfigError, Configuration
from ..providers.contracts import ProviderId, ProviderRecord
from .container import Container
from .contracts import PrivateConfigDocument
from .provider import run as encoding


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Configuration) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def encode_application(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("private config encoding requires canonical input")
        self.container.application = application.run(self.container.input.application)
        return self

    def encode_provider(self, *, name: ProviderId, record: ProviderRecord) -> Self:
        if name != record.name:
            raise ConfigError("invalid_provider", name)
        self.container.providers[name] = encoding.run(record)
        return self

    def materialize(self) -> PrivateConfigDocument:
        """Require application, every provider and active membership; emit flat schema2 JSON.

        Preserve admitted secrets/fields exactly, including empty strings. Detach the
        encoded document; no public presence flags substituted for private values.
        No file access, logging, auth resolution or defaulting here.
        """
        initial = self.container.input
        app = self.container.application
        if initial is None or app is None:
            raise RuntimeError("private config output requires input and application fields")
        if self.container.providers.keys() != initial.providers.keys():
            raise RuntimeError("private config output requires exactly every encoded provider")
        if initial.active_provider not in initial.providers:
            raise ConfigError("unknown_provider", initial.active_provider)

        providers = dict[str, JsonValue](self.container.providers.items())
        document: dict[str, JsonValue] = {
            "schema_version": initial.schema_version,
            "active_provider": initial.active_provider,
            "language": app["language"],
            "compaction_keep_recent_turns": app["compaction_keep_recent_turns"],
            "automatic_compaction_enabled": app["automatic_compaction_enabled"],
            "automatic_compaction_threshold_percent": app["automatic_compaction_threshold_percent"],
            "auto_event_enabled": app["auto_event_enabled"],
            "auto_event_base_probability": app["auto_event_base_probability"],
            "auto_event_growth_per_quiet_turn": app["auto_event_growth_per_quiet_turn"],
            "auto_event_max_probability": app["auto_event_max_probability"],
            "autonomous_burst_max_beats": app["autonomous_burst_max_beats"],
            "roteiro_enabled": app["roteiro_enabled"],
            "character_roteiro_alignment_enabled": app["character_roteiro_alignment_enabled"],
            "providers": providers,
        }
        return PrivateConfigDocument(deepcopy(document))
