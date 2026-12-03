from typing import Self

from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.sessions.turn.execute.contracts import TurnSettings

from .container import Container


class Pipe:
    """Ref Runner reads its resolved active config on every call (config.resolve_active_config).

    The caller captures one ActiveConfiguration per request under the config lock, so a
    concurrent /config update cannot mix values from two configurations inside a turn.
    """

    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: ActiveConfiguration) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def project(self) -> Self:
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Turn settings require an active configuration")
        provider = initial.provider.settings
        application = initial.application
        self.container.settings = TurnSettings(
            narrator_max_tokens=provider.max_tokens_narrator,
            character_max_tokens=provider.max_tokens_character,
            summarizer_max_tokens=provider.summarizer_max_tokens,
            context_max=provider.context_max,
            narrator_min_words=provider.narrator_min_words,
            character_max_sentences=provider.character_max_sentences,
            language=application.language,
            automatic_compaction_enabled=application.compaction.automatic_enabled,
            automatic_compaction_threshold_percent=application.compaction.threshold_percent,
            compaction_keep_recent_turns=application.compaction.keep_recent_turns,
            # Ref config.validate_config admits neither key, so the Runner's
            # config.get("watcher_enabled"/"disposition_feedback_enabled", False)
            # (runner.py:3947,3964,3980) is always off; no configuration can enable them.
            disposition_feedback_enabled=False,
            watcher_enabled=False,
            roteiro_enabled=application.direction.roteiro_enabled,
            character_roteiro_alignment_enabled=application.direction.character_alignment_enabled,
            auto_events=application.auto_events,
            autonomous_burst_max_beats=application.autonomous_burst_max_beats,
        )
        return self

    def materialize(self) -> TurnSettings:
        if self.container.settings is None:
            raise RuntimeError("Turn settings were not projected")
        return self.container.settings
