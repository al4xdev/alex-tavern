from dataclasses import dataclass

from backend_logic.roles.director.local.capture.contracts import CapturedHistoryRow


@dataclass(frozen=True, repr=False)
class Window:
    """New list, same captured rows/events: neither a deep copy nor a token budget.

    Caller owns the returned list; nested before-images retain captured identity.
    """

    history: list[CapturedHistoryRow]
    event_lines: tuple[str, ...]
