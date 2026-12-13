from backend_logic.roles.director.references.capture.contracts import References

from ..contracts import Roster


def run(initial: References) -> Roster:
    """Pure. Cast order of `references.actors`; presence exactly `references.present`."""
    present = frozenset(initial.present)
    return Roster(
        present=tuple((actor, name) for actor, name in initial.actors if actor in present),
        absent=tuple((actor, name) for actor, name in initial.actors if actor not in present),
    )
