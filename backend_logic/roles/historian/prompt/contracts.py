from dataclasses import dataclass
from typing import Literal

from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.state.history import ContentType
from backend_logic.world.characters.contracts import ActorId


@dataclass(frozen=True, repr=False)
class Event:
    """One evicted record as the Historian may be offered it, before public selection.

    Carries the stable historical author, never the control owner, and exposes no
    undo snapshot or plugin state. `audience` None means heard by everyone present.
    """

    turn_number: int
    speaker: ActorId | Literal["Narrator"]
    content_type: ContentType
    content: str
    audience: tuple[ActorId, ...] | None


@dataclass(frozen=True, repr=False)
class Input:
    """Raw directives stay intact; only their rendered block is stripped.

    `references` must know every speaker offered: an unknown author raises, so an
    internal ID can never become a label. Source `summarizer.py` 21..87, with two
    declared divergences: records with any audience (whisper, zone, cluster) are not
    public history and are dropped here, as are thoughts; the Source dropped thoughts only.
    """

    story_summary: str
    narrator_directives: str
    references: References
    events: tuple[Event, ...]


@dataclass(frozen=True, repr=False)
class Prompt:
    """`public_events` counts the events that survived selection into `user`."""

    system: str
    user: str
    public_events: int
