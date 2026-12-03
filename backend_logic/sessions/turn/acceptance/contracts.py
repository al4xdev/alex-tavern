from dataclasses import dataclass

from ..draft.contracts import InputDraft


@dataclass(frozen=True, repr=False)
class Input:
    draft: InputDraft
    # Resolution owner counts admitted/completed beats, never unadmitted proposals.
    accepted_resolution_count: int


@dataclass(frozen=True)
class NoInputAccepted:
    """Parent discards draft AND prepared compaction; external audit is not rolled back."""


@dataclass(frozen=True)
class NeedsFinalization:
    # Source runner1452: only accepted resolutions require final planning.
    planning_required: bool


type Output = NoInputAccepted | NeedsFinalization
