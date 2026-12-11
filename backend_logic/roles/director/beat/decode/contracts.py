from dataclasses import dataclass
from typing import Literal

from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.state.history import InputHistory
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene

# Exactly the top-level properties `schema.run` declares. The decoder refuses any other
# key, so a field added by a schema wrapper must be removed by a wrapper of this run.
CORE_KEYS = frozenset(
    {
        "scene_blocking",
        "next_speakers",
        "perception_events",
        "scene_update",
        "mood_updates",
        "physical_proposal",
        "zone_moves",
        "zone_link_updates",
        "decision_requests",
        "decision_responses",
        "time_skip_ticks",
        "time_skip_summary",
        "manifested_event_index",
    }
)


@dataclass(frozen=True, repr=False)
class Input:
    """One Director response object, already admitted against the request's schema.

    Admission rejected keys that schema did not declare, so `document` holds only
    declared properties; their values are still untrusted model output. `references`
    are the public names the prompt and schema used for this beat.
    """

    document: dict[str, JsonValue]
    references: References
    forced_speaker: ActorId | Literal["Narrator"] | None
    characters: dict[ActorId, Character]
    scene: Scene
    history: InputHistory
