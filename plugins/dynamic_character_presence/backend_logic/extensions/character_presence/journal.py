from backend_logic.plugins.space import run as space
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId

from .contracts import PLUGIN_ID, Applied, Rejected, Roster


def _names(roster: Roster, actors: tuple[ActorId, ...]) -> list[JsonValue]:
    public = dict((*roster.present, *roster.absent))
    return [public[actor] for actor in actors]


def record(outcome: Applied | Rejected, roster: Roster, *, turn_number: int | None) -> None:
    """Owner journal evidence (`plugins/events.jsonl`); public names, never ids."""
    plugin = space.run(PLUGIN_ID)
    if isinstance(outcome, Rejected):
        plugin.event(
            "presence_update_rejected", {"reason": outcome.reason, "turn_number": turn_number}
        )
        return
    plugin.event(
        "presence_update_applied",
        {
            "arrivals": _names(roster, outcome.arrivals),
            "departures": _names(roster, outcome.departures),
            "turn_number": turn_number,
        },
    )
