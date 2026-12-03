from dataclasses import dataclass


@dataclass(repr=False)
class Act:
    act_id: str
    summary: str
    exit_condition: str
    duration_ticks: int
    world_event: str


@dataclass(repr=False)
class Direction:
    premise: str
    acts: list[Act]
    act_index: int
    act_started_tick: int
