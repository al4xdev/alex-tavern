from ..contracts import Roster


def run(initial: Roster) -> str:
    """Public names only. Every present actor is listed alike: no actor is singled out."""
    present = ", ".join(name for _, name in initial.present) or "nobody"
    absent = ", ".join(name for _, name in initial.absent) or "nobody"
    return (
        f"PRESENCE: In the scene now: {present}. Elsewhere and able to arrive: {absent}. "
        "When someone arrives or leaves during this beat, list their names in "
        "presence_update.arrivals or presence_update.departures and show the arrival or "
        "departure in perception_events; otherwise set presence_update to null."
    )
