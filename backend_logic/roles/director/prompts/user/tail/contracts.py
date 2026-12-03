"""Director user text after CURRENT MOODS: direction, upcoming event, plugin context, routing."""

from dataclasses import dataclass

from backend_logic.roles.director.prompts.user.scene.contracts import UserScene
from backend_logic.roles.director.references.forced.contracts import ForcedReference


@dataclass(frozen=True, repr=False)
class Input:
    """Continues the scene list; every section is omitted when its input is empty/absent.

    The routing constraint is an explicit program request (an effective force), never narrative
    focus or control ownership. Direction lines are Director-only spoilers: no other role's
    prompt may reuse this contract.
    """

    scene: UserScene
    direction_lines: tuple[str, ...] | None
    narrator_hint: str
    extra_context: tuple[str, ...]
    forced: ForcedReference


@dataclass(frozen=True, repr=False)
class UserPrompt:
    """Complete user text, joined from the same list the earlier segments extended.

    Callers that still hold the scene list see the appended tail in it; do not extend it again.
    """

    text: str
