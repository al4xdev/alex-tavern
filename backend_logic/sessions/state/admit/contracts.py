from dataclasses import dataclass

from ..contracts import SessionState


@dataclass(frozen=True, repr=False)
class Input:
    """A shape-admitted state (sessions/state/wire). Read only; never repaired.

    Checks, as the Source load path does, the current world and EVERY input's undo
    snapshot: physical registry and actor coverage, scene physical authority, direction,
    front presence/physical evidence/graph, presence-edit front snapshots, and that each
    automatic checkpoint binding is owned by an automatic stack entry ending just before it.
    """

    state: SessionState
