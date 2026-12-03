from typing import Self

from ...application.contracts import (
    ApplicationSettings,
    AutoEventPolicy,
    CompactionPolicy,
    StoryDirection,
)
from ...contracts import ConfigError
from ...providers.contracts import ProviderRecord, ProviderSettings, Secret
from ..contracts import ActiveConfiguration
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: ActiveConfiguration) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def detach_known_fields(self) -> Self:
        """Copy application policies, all nine common fields and private Secret records.

        Input is already admitted; preserve empty model/secret and all current values.
        Do not re-admit, default, redact, serialize, acquire credentials or copy unrelated
        providers. Every mutable core-owned field must be independent of the input.
        Extension copying belongs to its owning typed port, not generic deepcopy/JSON.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("snapshot requires input")
        application = initial.application
        settings = initial.provider.settings
        self.container.application = ApplicationSettings(
            language=application.language,
            compaction=CompactionPolicy(
                keep_recent_turns=application.compaction.keep_recent_turns,
                automatic_enabled=application.compaction.automatic_enabled,
                threshold_percent=application.compaction.threshold_percent,
            ),
            auto_events=AutoEventPolicy(
                enabled=application.auto_events.enabled,
                base_probability=application.auto_events.base_probability,
                growth_per_quiet_turn=application.auto_events.growth_per_quiet_turn,
                max_probability=application.auto_events.max_probability,
            ),
            autonomous_burst_max_beats=application.autonomous_burst_max_beats,
            direction=StoryDirection(
                roteiro_enabled=application.direction.roteiro_enabled,
                character_alignment_enabled=application.direction.character_alignment_enabled,
            ),
        )
        self.container.settings = ProviderSettings(
            api_base=settings.api_base,
            model=settings.model,
            context_max=settings.context_max,
            max_tokens_narrator=settings.max_tokens_narrator,
            max_tokens_character=settings.max_tokens_character,
            narrator_min_words=settings.narrator_min_words,
            character_max_sentences=settings.character_max_sentences,
            summarizer_max_tokens=settings.summarizer_max_tokens,
            llm_timeout_seconds=settings.llm_timeout_seconds,
        )
        self.container.secrets = {
            name: Secret(secret.value) for name, secret in initial.provider.secrets.items()
        }
        return self

    def snapshot_extension(self) -> Self:
        if (
            self.container.input is None
            or self.container.application is None
            or self.container.settings is None
            or self.container.secrets is None
        ):
            raise RuntimeError("extension snapshot requires detached core fields")
        try:
            self.container.extension = self.container.input.provider.extension.snapshot()
        except Exception as error:
            raise ConfigError("invalid_extension", self.container.input.provider.name) from error
        return self

    def confirm_snapshot(self) -> Self:
        """Require all copies; known thinking policy must equal the source policy.

        Changed policy fails invalid_extension; never recompute vendor defaults. The
        owning extension contract must preserve its other typed fields and isolation;
        core cannot prove those semantics from the Protocol. Mark confirmed only last.
        """
        if (
            self.container.input is None
            or self.container.application is None
            or self.container.settings is None
            or self.container.secrets is None
            or self.container.extension is None
        ):
            raise RuntimeError("snapshot confirmation requires complete detached fields")
        if (
            self.container.extension.thinking_enabled
            != self.container.input.provider.extension.thinking_enabled
        ):
            raise ConfigError("invalid_extension", self.container.input.provider.name)
        self.container.snapshot_confirmed = True
        return self

    def materialize(self) -> ActiveConfiguration:
        """Require confirmed copies; retain source provider identity and detached records."""
        if (
            self.container.input is None
            or self.container.application is None
            or self.container.settings is None
            or self.container.secrets is None
            or self.container.extension is None
            or self.container.snapshot_confirmed is not True
        ):
            raise RuntimeError("snapshot output requires confirmed detached fields")
        return ActiveConfiguration(
            application=self.container.application,
            provider=ProviderRecord(
                name=self.container.input.provider.name,
                settings=self.container.settings,
                secrets=self.container.secrets,
                extension=self.container.extension,
            ),
        )
