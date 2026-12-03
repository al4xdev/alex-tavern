from dataclasses import dataclass
from typing import Protocol

from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.runtime.config.application.contracts import RecentTurnCount
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionId

from ..assemble.contracts import Assembled, Before, Binding, Draft
from ..contracts import Report
from ..retention.contracts import Pressure


class BeforeCommit(Protocol):
    """The `compaction.before_commit` step (Source `filter_strict`, runner.py 3470-3477).

    Receives a detached draft and returns the draft to publish. Plugin ordering, isolation
    and the disable-on-failure policy (segment18 case 9) belong to the plugin runtime, not here;
    any exception propagates and fails the preparation.
    """

    async def __call__(self, draft: Draft) -> Draft: ...


@dataclass(frozen=True, repr=False)
class Input:
    """Everything loaded by the caller under the session lock; nothing is read here.

    `turn_number` is the caller's turn for the Historian's observability; the Source used the
    cutoff when absent (runner.py 3461). `output_tokens` is the resolved `summarizer_max_tokens`.
    `references` must know every author in the history being evicted.
    """

    session_id: SessionId
    turn_number: int | None
    binding: Binding
    before: Before
    narrator_directives: str
    references: References
    keep_recent: RecentTurnCount
    pressure: Pressure | None
    context_max: TokenCount
    output_tokens: TokenCount


@dataclass(frozen=True, repr=False)
class Prepared:
    """A publishable compaction plus the unit counts its later events continue from.

    The Source kept `completed_units`/`total_units` on `CompactionPreparation` so that
    `checkpointing`, `committing`, `completed` and `failed` repeat them (runner.py 3567-3627).
    """

    assembled: Assembled
    completed_units: int
    total_units: int


type Output = Report | Prepared
