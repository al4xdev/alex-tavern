"""Code-owned scalars. Only a separate qualitative projection may reach prompts."""

from dataclasses import dataclass

from .contracts import ActorId


@dataclass
class Disposition:
    # Bounds and baseline/gravity relations require admission, not merely float typing.
    baseline: float
    value: float
    gravity: float


@dataclass(repr=False)
class Dispositions:
    # Axis names are registry keys: source models.py562–584 retains persisted axes.
    per_dyad: dict[ActorId, dict[ActorId, dict[str, Disposition]]]
