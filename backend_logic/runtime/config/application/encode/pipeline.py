from typing import Self

from ..contracts import ApplicationSettings
from .container import Container
from .contracts import Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: ApplicationSettings) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def encode_fields(self) -> Self:
        """Explicitly encode eleven known fields, preserving false/empty/zero values.

        No asdict/vars or private config dump; return detached scalar wire fields.
        This shared codec neither asserts global privacy nor changes admitted policy.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("application encoding requires admitted settings")
        self.container.fields = Output(
            language=initial.language,
            compaction_keep_recent_turns=initial.compaction.keep_recent_turns,
            automatic_compaction_enabled=initial.compaction.automatic_enabled,
            automatic_compaction_threshold_percent=initial.compaction.threshold_percent,
            auto_event_enabled=initial.auto_events.enabled,
            auto_event_base_probability=initial.auto_events.base_probability,
            auto_event_growth_per_quiet_turn=initial.auto_events.growth_per_quiet_turn,
            auto_event_max_probability=initial.auto_events.max_probability,
            autonomous_burst_max_beats=initial.autonomous_burst_max_beats,
            roteiro_enabled=initial.direction.roteiro_enabled,
            character_roteiro_alignment_enabled=initial.direction.character_alignment_enabled,
        )
        return self

    def materialize(self) -> Output:
        """Require completed fields; no input mutation or defaults supplied during encoding."""
        if self.container.fields is None:
            raise RuntimeError("application encoding requires completed fields")
        return self.container.fields.copy()
