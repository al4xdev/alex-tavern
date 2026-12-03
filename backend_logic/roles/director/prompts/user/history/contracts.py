"""Partial Director text through HISTORY and accepted events, before CURRENT SCENE."""

from dataclasses import dataclass
from typing import Literal

from backend_logic.roles.director.prompts.user.prefix.contracts import UserPrefix
from backend_logic.roles.director.prompts.user.prepare.contracts import PreparedHistory
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.state.history import ContentType
from backend_logic.world.characters.contracts import ActorId


@dataclass(frozen=True, repr=False)
class HistoryEntry:
    """Normalized record view for Director history rendering without control ownership."""

    turn_number: int
    speaker: ActorId | Literal["Narrator"]
    content_type: ContentType
    content: str
    audience: tuple[ActorId, ...] | None


@dataclass(frozen=True, repr=False)
class Input:
    """Continues the owned prefix list with the same prepared references/history/events.

    GlobalHistory omits the accepted front events section; LocalHistory renders it.
    No human control ownership or token-budget trimming authority enters this contract.
    """

    prefix: UserPrefix
    references: References
    history: PreparedHistory
    event_lines: tuple[str, ...]


@dataclass(frozen=True, repr=False)
class UserHistory:
    """Same owned list as prefix.lines extended through accepted front events.

    The wrapper is frozen, not its list. Later rendering continues this list.
    """

    lines: list[str]
