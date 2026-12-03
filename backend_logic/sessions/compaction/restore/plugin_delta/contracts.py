from dataclasses import dataclass

from ....state.extensions import PluginDocuments
from ...checkpoint.contracts import PluginDelta


@dataclass(frozen=True, repr=False)
class Input:
    """Current plugin documents and the checkpoint's forward delta. Neither is mutated."""

    current: PluginDocuments
    deltas: list[PluginDelta]


@dataclass(frozen=True, repr=False)
class Output:
    """`restored` has every non-conflicting path inverted; conflicting paths keep the
    current value. `conflicts` maps a plugin id to its conflicting pointers, in the order
    found (the delta is visited newest-first, as in the Source)."""

    restored: PluginDocuments
    conflicts: dict[str, list[str]]
