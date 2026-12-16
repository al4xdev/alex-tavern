from dataclasses import dataclass


@dataclass(frozen=True, repr=False)
class Input:
    pass


@dataclass(frozen=True, repr=False)
class CharacterSummary:
    name: str


@dataclass(frozen=True, repr=False)
class SessionSummary:
    """Listing row. `turn_count` keeps the source's retained wire meaning: the number of
    history RECORDS (ref store/sessions.py:173,193 `len(game.history)`), not inputs.
    D groups records per input, so it is the sum over the undo-suffix inputs; records
    evicted into a compaction summary are not counted, as in the source's flat list.
    """

    session_id: str
    characters: list[CharacterSummary]
    scene_location: str
    turn_count: int
    created_at: str
    revision: int
    compaction_depth: int
    schema_version: int
    compatible: bool
