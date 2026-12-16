from dataclasses import dataclass

from backend_logic.runtime.config.application.contracts import RecentTurnCount
from backend_logic.runtime.config.providers.contracts import TokenCount

from ....state.contracts import SessionState
from ..preparation.contracts import Input as PreparationInput
from ..retention.contracts import Pressure


@dataclass(frozen=True)
class Settings:
    """Active configuration captured by the operation owner (Source `self.config.get`).

    `keep_recent` is `compaction_keep_recent_turns`, `output_tokens` is `summarizer_max_tokens`
    and `context_max` is only reported back in the results.
    """

    keep_recent: RecentTurnCount
    context_max: TokenCount
    output_tokens: TokenCount


@dataclass(frozen=True)
class Manual:
    """`compact_session`: no measurement; the Historian is observed at the cutoff turn."""


@dataclass(frozen=True)
class Automatic:
    """The turn gate: the measurement that reached the threshold, and the turn being played."""

    turn_number: int
    pressure: Pressure


type Occasion = Manual | Automatic


@dataclass(frozen=True, repr=False)
class Input:
    """`state` was loaded under the session lock that the caller still holds.

    `backup_names` lists the session backups directory (empty when it does not exist);
    `created_at` comes from the caller's clock. The state is only read here.
    """

    state: SessionState
    backup_names: tuple[str, ...]
    occasion: Occasion
    created_at: str
    settings: Settings


type Output = PreparationInput
