from dataclasses import dataclass
from typing import Protocol

from backend_logic.runtime.config.providers.contracts import TokenCount

from ....state.extensions import PluginDocuments
from ....state.history import InputHistory
from ....state.history_encode.contracts import HistoryImage
from ...contracts import CompactedState
from ...history.partition.contracts import Partition
from ..contracts import Compacted, Trigger
from ..retention.contracts import Pressure


class HistoryEncoder(Protocol):
    """The canonical history wire; `state.history_encode.run` in production."""

    # Positional-only: `history_encode.run(initial)` must satisfy the port by shape.
    def __call__(self, history: InputHistory, /) -> HistoryImage: ...


@dataclass(frozen=True, repr=False)
class Binding:
    """Identity and clock of this compaction, chosen by the caller under the session lock.

    `created_at` is injected, not read here: the Source stamped `datetime.now(UTC)` in the
    middle of assembly (runner.py 3490), which made the step impure. `stack_depth` counts the
    entries already on the compaction stack; `parent_id` is the top one, if any.
    """

    checkpoint_id: str
    parent_id: str | None
    trigger: Trigger
    created_at: str
    base_revision: int
    stack_depth: int


@dataclass(frozen=True, repr=False)
class Before:
    history: InputHistory
    story_summary: str
    plugins: PluginDocuments


@dataclass(frozen=True, repr=False)
class Draft:
    """The only state a pre-commit step may change (Source `CompactionDraft`).

    Arrives after the `compaction.before_commit` step; that step is not part of this
    package, which only decides whether the result is publishable.
    """

    history: InputHistory
    story_summary: str
    plugins: PluginDocuments


@dataclass(frozen=True, repr=False)
class Input:
    binding: Binding
    before: Before
    partition: Partition
    draft: Draft
    pressure: Pressure | None
    context_max: TokenCount


@dataclass(frozen=True)
class Hashes:
    before_history: str
    before_story_summary: str
    after_history: str
    after_story_summary: str


@dataclass(frozen=True, repr=False)
class Assembled:
    state: CompactedState
    result: Compacted


type Output = Assembled
