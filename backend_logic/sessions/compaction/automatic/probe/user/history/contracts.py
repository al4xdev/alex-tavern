from dataclasses import dataclass

from backend_logic.roles.director.prompts.user.history.contracts import UserHistory

from ..prefix.contracts import PrefixProbe


@dataclass(frozen=True, repr=False)
class HistoryProbe:
    """Preserve the actual S11 product plus extended history/event lines."""

    prefix: PrefixProbe
    history: UserHistory
