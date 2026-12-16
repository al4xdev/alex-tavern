import re
import unicodedata
from copy import deepcopy
from difflib import SequenceMatcher
from typing import Self

from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.perception.scope.contracts import ScopedEvent, SourceIndex

from .container import Container, Stage
from .contracts import (
    ApplyCanon,
    ApplyTimeSkip,
    CanonLog,
    Input,
    Output,
    SiblingZonesLinkedEvent,
    TimeSkipEvent,
    UpdateMoods,
    UpdateScene,
    ZoneLinkDroppedEvent,
)

MAX_PHYSICAL_FACTS = 40
FACT_SYNONYM_THRESHOLD = 0.75
_ATTRIBUTION_FRAME = re.compile(r'^[A-Za-zÀ-ÿ0-9 _.-]{1,40}:\s*"([\s\S]*)"\s*$')


def _unframe_speech(text: str) -> str:
    match = _ATTRIBUTION_FRAME.match(text.strip())
    return match.group(1) if match else text


def _comparable_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", _unframe_speech(text).casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.split())


def _canonical_fact_key(key: str) -> str:
    return " ".join(sorted(_comparable_text(key).replace("_", " ").split()))


def _fact_key_admissible(key: str, facts: dict[str, str]) -> bool:
    if key in facts:
        return True
    canonical = _canonical_fact_key(key)
    return not any(
        SequenceMatcher(None, canonical, _canonical_fact_key(existing)).ratio()
        > FACT_SYNONYM_THRESHOLD
        for existing in facts
    )


def _evict_oldest_facts(facts: dict[str, str]) -> None:
    while len(facts) > MAX_PHYSICAL_FACTS:
        facts.pop(next(iter(facts)))


def _update_scene(state: SessionState, scene_update: dict[str, str | None] | None) -> None:
    if not scene_update:
        return
    location = scene_update.get("location")
    if isinstance(location, str) and location.strip():
        normalized_location = location.strip()
        if normalized_location != state.scene.location:
            state.scene.location = normalized_location
            state.scene.physical_facts.clear()
    time_of_day = scene_update.get("time_of_day")
    if isinstance(time_of_day, str) and time_of_day.strip():
        state.scene.time_of_day = time_of_day.strip()
    for key, value in scene_update.items():
        if key in {"location", "time_of_day"}:
            continue
        if value is not None and not _fact_key_admissible(key, state.scene.physical_facts):
            continue
        if value is None:
            state.scene.physical_facts.pop(key, None)
        else:
            state.scene.physical_facts.pop(key, None)
            state.scene.physical_facts[key] = value
    _evict_oldest_facts(state.scene.physical_facts)


def _link_prefix_siblings(state: SessionState, zone: str, *, log: CanonLog | None) -> None:
    prefix = zone.split(",")[0].strip().lower()
    if not prefix or "," not in zone:
        return
    for other in list(state.scene.zones):
        if other == zone or "," not in other:
            continue
        if other.split(",")[0].strip().lower() != prefix:
            continue
        linked = False
        if other not in state.scene.zones[zone]:
            state.scene.zones[zone].append(other)
            linked = True
        if zone not in state.scene.zones[other]:
            state.scene.zones[other].append(zone)
            linked = True
        if linked and log is not None:
            log.record(SiblingZonesLinkedEvent(state.session_id, zone, other, prefix))


def _open_new_zones(
    state: SessionState,
    zone_moves: dict[ActorId, str],
    new_zones: list[str],
    *,
    log: CanonLog | None,
) -> None:
    for zone in new_zones:
        if zone in state.scene.zones:
            continue
        origins = {
            state.scene.positions.get(mover)
            for mover, destination in zone_moves.items()
            if destination == zone
        }
        audible = sorted(origin for origin in origins if origin and origin in state.scene.zones)
        state.scene.zones[zone] = audible
        for origin in audible:
            if zone not in state.scene.zones[origin]:
                state.scene.zones[origin].append(zone)
        _link_prefix_siblings(state, zone, log=log)


def _apply_zone_links(
    state: SessionState,
    raw: dict[str, list[str]],
    step: int,
    *,
    log: CanonLog | None,
) -> None:
    for zone, audible in raw.items():
        if zone not in state.scene.zones:
            continue
        if not audible:
            state.scene.zones[zone] = []
            continue
        known = [other for other in audible if other in state.scene.zones]
        dropped = [other for other in audible if other not in state.scene.zones]
        if dropped and log is not None:
            log.record(
                ZoneLinkDroppedEvent(SessionId(state.session_id), step, zone, tuple(dropped))
            )
        merged = list(state.scene.zones[zone])
        for other in known:
            if other not in merged:
                merged.append(other)
        state.scene.zones[zone] = merged


def _apply_canon(
    initial: ApplyCanon, *, log: CanonLog | None
) -> tuple[SessionState, dict[str, str | None] | None]:
    state = deepcopy(initial.state)
    scene_up = initial.scene_update
    zone_moves = initial.zone_moves
    if zone_moves and scene_up and "location" in scene_up:
        present = {cid for cid in state.scene.present_characters if cid in state.characters}
        if not present.issubset(set(zone_moves)):
            scene_up = {k: v for k, v in scene_up.items() if k != "location"}
    if scene_up:
        _update_scene(state, scene_up)

    new_zones = [z for z in zone_moves.values() if z not in state.scene.zones]
    if new_zones and not state.scene.zones:
        stage = (state.scene.location or "").strip()[:60] or "palco"
        state.scene.zones[stage] = []
        for cid in state.scene.present_characters:
            if cid != "Player" and cid in state.characters:
                state.scene.positions[cid] = stage
    _open_new_zones(state, zone_moves, new_zones, log=log)
    for moved_id, zone in zone_moves.items():
        state.scene.positions[moved_id] = zone
    if initial.zone_link_updates:
        _apply_zone_links(state, initial.zone_link_updates, initial.step, log=log)
    return state, scene_up


def _apply_time_skip(
    initial: ApplyTimeSkip, *, log: CanonLog | None
) -> tuple[SessionState, ScopedEvent | None]:
    state = deepcopy(initial.state)
    ticks = max(0, min(8, initial.ticks)) if type(initial.ticks) is int else 0
    if not ticks:
        return state, None
    summary = initial.summary.strip()[:300]
    state.narrative_tick += ticks
    witnesses = tuple(
        cid for cid in state.scene.present_characters if cid != "Player" and cid in state.characters
    )
    event = (
        ScopedEvent(
            source_index=SourceIndex(initial.next_event_index),
            kind="observation",
            subject="Narrator",
            content=summary,
            witnesses=witnesses,
            proposed_witness_count=len(witnesses),
        )
        if summary
        else None
    )
    if log is not None:
        log.record(
            TimeSkipEvent(state.session_id, initial.step, ticks, summary, state.narrative_tick)
        )
    return state, event


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Turn-canon step requires stage {stage}")

    def apply(self, *, log: CanonLog | None = None) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Turn canon requires input")
        match initial:
            case ApplyCanon():
                state, scene_up = _apply_canon(initial, log=log)
                self.container.output = Output(state=state, scene_update=scene_up)
            case ApplyTimeSkip():
                state, event = _apply_time_skip(initial, log=log)
                self.container.output = Output(state=state, appended_event=event)
            case UpdateScene(src_state, scene_up):
                state = deepcopy(src_state)
                _update_scene(state, scene_up)
                self.container.output = Output(state=state)
            case UpdateMoods(src_state, mood_updates):
                state = deepcopy(src_state)
                for cid, mood in mood_updates.items():
                    if cid in state.characters:
                        state.characters[cid].mind.current_mood = mood
                self.container.output = Output(state=state)
        self.container.stage = "applied"
        return self

    def materialize(self) -> Output:
        self._require("applied")
        if self.container.output is None:
            raise RuntimeError("Turn canon has not completed")
        return self.container.output
