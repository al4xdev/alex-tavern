from ..application.contracts import (
    AutoEventPolicy,
    AutonomousBeatLimit,
    CompactionPolicy,
    Probability,
    RecentTurnCount,
    StoryDirection,
    ThresholdPercent,
)
from ..providers.contracts import ProviderId, Registry
from .contracts import DefaultCandidate
from .pipeline import Pipe


def run(initial: Registry) -> DefaultCandidate:
    # fmt: off
    pipe = (
        Pipe
            .get(initial)
                .prepare_application(
                    language="Portuguese",
                    compaction=CompactionPolicy(RecentTurnCount(200), False, ThresholdPercent(80)),
                    auto_events=AutoEventPolicy(
                        enabled=True,
                        base_probability=Probability(0.05),
                        growth_per_quiet_turn=Probability(0.12),
                        max_probability=Probability(0.85),
                    ),
                    autonomous_burst_max_beats=AutonomousBeatLimit(6),
                    direction=StoryDirection(False, False),
                )
                    .encode_application()
                        .select_active(name=ProviderId("llama_cpp"))
    )
    # fmt: on
    for spec in initial.entries:
        pipe.read_provider_default(spec=spec)
    return pipe.materialize(schema_version=2)
