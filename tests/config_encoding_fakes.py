"""Typed codec fixtures shared by public/private composition rehearsals, never runtime."""

from typing import Self

import pytest

from backend_logic.runtime.config.application.encode.contracts import Output
from backend_logic.runtime.config.application.encode.pipeline import Pipe
from backend_logic.runtime.config.providers.contracts import ProviderSettings
from backend_logic.storage.files import JsonValue


class SimulatedApplicationEncoder(Pipe):
    def encode_fields(self) -> Self:
        app = self.container.input
        if app is None:
            raise RuntimeError("application codec fixture requires admitted settings")
        self.container.fields = {
            "language": app.language,
            "compaction_keep_recent_turns": app.compaction.keep_recent_turns,
            "automatic_compaction_enabled": app.compaction.automatic_enabled,
            "automatic_compaction_threshold_percent": app.compaction.threshold_percent,
            "auto_event_enabled": app.auto_events.enabled,
            "auto_event_base_probability": app.auto_events.base_probability,
            "auto_event_growth_per_quiet_turn": app.auto_events.growth_per_quiet_turn,
            "auto_event_max_probability": app.auto_events.max_probability,
            "autonomous_burst_max_beats": app.autonomous_burst_max_beats,
            "roteiro_enabled": app.direction.roteiro_enabled,
            "character_roteiro_alignment_enabled": app.direction.character_alignment_enabled,
        }
        return self

    def materialize(self) -> Output:
        if self.container.fields is None:
            raise RuntimeError("application codec requires completed fields")
        return self.container.fields


def install_application_encoder(monkeypatch: pytest.MonkeyPatch) -> None:
    # Patch run's local class binding rather than recursively replacing the inherited factory.
    from backend_logic.runtime.config.application.encode import run as module

    monkeypatch.setattr(module, "Pipe", SimulatedApplicationEncoder)


def common_document(settings: ProviderSettings) -> dict[str, JsonValue]:
    return {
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
