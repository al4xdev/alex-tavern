"""Turn settings come from the active configuration, as ref Runner reads self.config per call."""

from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.runtime.config.active.run import run as select_active
from backend_logic.runtime.config.application.contracts import RecentTurnCount, ThresholdPercent
from backend_logic.runtime.config.decode.run import run as decode_config
from backend_logic.runtime.config.defaults.run import run as defaults
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    SentenceCount,
    TokenCount,
    WordCount,
)
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.sessions.turn.settings import run as turn_settings


def test_every_turn_budget_and_policy_comes_from_the_selected_configuration() -> None:
    specifications = Registry((Llama(), DeepSeek())).specifications()
    configuration = decode_config(defaults(specifications), registry=specifications)
    # Distinct values per field so a crossed wire (e.g. character<->summarizer) fails.
    provider = configuration.providers[ProviderId("llama_cpp")].settings
    provider.max_tokens_narrator = TokenCount(24576)
    provider.max_tokens_character = TokenCount(12288)
    provider.summarizer_max_tokens = TokenCount(2048)
    provider.context_max = TokenCount(65536)
    provider.narrator_min_words = WordCount(170)
    provider.character_max_sentences = SentenceCount(4)
    application = configuration.application
    application.language = "Portuguese"
    application.compaction.automatic_enabled = True
    application.compaction.threshold_percent = ThresholdPercent(80)
    application.compaction.keep_recent_turns = RecentTurnCount(200)
    application.direction.roteiro_enabled = True
    application.direction.character_alignment_enabled = True

    settings = turn_settings.run(select_active(configuration))

    assert settings.narrator_max_tokens == 24576
    assert settings.character_max_tokens == 12288
    assert settings.summarizer_max_tokens == 2048
    assert settings.context_max == 65536
    assert settings.narrator_min_words == 170
    assert settings.character_max_sentences == 4
    assert settings.language == "Portuguese"
    assert settings.automatic_compaction_enabled is True
    assert settings.automatic_compaction_threshold_percent == 80
    assert settings.compaction_keep_recent_turns == 200
    assert settings.roteiro_enabled is True
    assert settings.character_roteiro_alignment_enabled is True
    # Ref config.validate_config never admits these keys, so the Runner always sees False.
    assert settings.watcher_enabled is False
    assert settings.disposition_feedback_enabled is False
