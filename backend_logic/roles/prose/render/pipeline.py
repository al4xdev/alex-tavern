import difflib
import json
import re
from dataclasses import replace
from typing import Self

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.perception.clusters.contracts import Input as ClusterInput
from backend_logic.world.perception.clusters.run import run as compute_clusters
from backend_logic.world.perception.scope.contracts import ScopedEvent
from backend_logic.world.scene.contracts import Scene

from .container import Container, Stage
from .contracts import (
    AGENT,
    PROSE_SYSTEM,
    REPETITION_CORRECTION,
    Input,
    ModelCall,
    visible_prose_events,
    visible_prose_history,
)

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_STRIP_SPLIT = re.compile(r"(?<=[.!?…])\s+")
_MIN_SENTENCE_CHARS = 25
_SIMILARITY_THRESHOLD = 0.85
_PER_SENTENCE_ECHO_THRESHOLD = 0.8

_PROSE_SCHEMA: JsonValue = {
    "type": "object",
    "properties": {"narration": {"type": "string"}},
    "required": ["narration"],
    "additionalProperties": False,
}


def _normalize_dashes(text: str) -> str:
    return (
        text.replace(" \u2014 ", ", ")
        .replace("\u2014", ", ")
        .replace(" \u2013 ", "-")
        .replace("\u2013", "-")
    )


def _canonical_name(speaker: ActorId | str, characters: dict[ActorId, Character]) -> str:
    if speaker == "Narrator":
        return "Narrator"
    if speaker in characters:
        return characters[ActorId(speaker)].mind.name
    return str(speaker)


def _transcript_content(record: HistoryRecord, characters: dict[ActorId, Character]) -> str:
    if record.content_type != "speech":
        return record.content
    label = _canonical_name(record.speaker, characters)
    if record.audience is None:
        return f"{label} fala"
    audience = ", ".join(_canonical_name(cid, characters) for cid in record.audience)
    return f"{label} fala baixo (só {audience} percebem)"


def _stage_event_content(event: ScopedEvent, characters: dict[ActorId, Character]) -> str:
    if event.kind != "audible_speech":
        return event.content
    subject = _canonical_name(event.subject, characters)
    witnesses = [_canonical_name(cid, characters) for cid in event.witnesses]
    audience = ", ".join(witnesses) if witnesses else "os presentes"
    return f"{subject} diz algo audível para {audience}"


def _trim_records(
    records: list[HistoryRecord], context_max: int | None, max_tokens: int
) -> list[HistoryRecord]:
    if context_max is None or not records:
        return records
    budget = int(context_max * 0.7) - max_tokens
    if budget <= 0:
        return []
    kept: list[HistoryRecord] = []
    used = 0
    for rec in reversed(records):
        cost = len(rec.content) // 4
        if kept and used + cost > budget:
            break
        kept.append(rec)
        used += cost
    kept.reverse()
    return kept


def _staging_lines(
    scene: Scene,
    characters: dict[ActorId, Character],
    viewers: frozenset[ActorId],
) -> list[str]:
    if not scene.zones:
        return []
    occupied = {position for cid, position in scene.positions.items() if cid in viewers}
    zones = {zone: audible for zone, audible in scene.zones.items() if zone in occupied}
    if not zones:
        return []
    lines = ["STAGING (zone graph; audibility is one-way as listed):"]
    for zone, audible in zones.items():
        visible_edges = [other for other in audible if other in zones]
        isolated = [z for z in zones if z != zone and z not in visible_edges]
        occupants = [
            _canonical_name(cid, characters)
            for cid, position in scene.positions.items()
            if position == zone and cid in viewers
        ]
        hears = (
            ", ".join(visible_edges)
            if visible_edges
            else "nothing outside itself (acoustically isolated)"
        )
        iso = ", ".join(isolated) if isolated else "none"
        who = ", ".join(occupants) if occupants else "nobody"
        lines.append(f"  {zone}: hears {hears} | isolated from: {iso} | inside: {who}")
    return lines


def _blocking_lines(
    blocking: dict[ActorId, str],
    characters: dict[ActorId, Character],
    viewers: frozenset[ActorId],
) -> list[str]:
    if not blocking:
        return []
    lines = [
        f"  {_canonical_name(cid, characters)}: {where}"
        for cid, where in blocking.items()
        if cid in viewers and cid in characters
    ]
    if not lines:
        return []
    return [
        "BLOCKING (where each person is standing right now; narrate from it, "
        "do not contradict it):",
        *lines,
    ]


def _normalize_sentence(text: str) -> str:
    return " ".join(text.lower().split())


def _split_sentences(pattern: re.Pattern[str], text: str) -> list[str]:
    parts: list[str] = []
    pos = 0
    for match in pattern.finditer(text):
        parts.append(text[pos : match.start()])
        pos = match.end()
    parts.append(text[pos:])
    return parts


def _qualifying_sentences(text: str) -> list[str]:
    return [
        norm
        for part in _split_sentences(_SENTENCE_SPLIT, text)
        if len(norm := _normalize_sentence(part)) >= _MIN_SENTENCE_CHARS
    ]


def _repeats_prior_narration(new_text: str, history: list[HistoryRecord]) -> bool:
    prior_texts = [r.content for r in history if r.content_type == "narration"]
    if not prior_texts:
        return False
    whole_new = _normalize_sentence(new_text)
    for prior in prior_texts:
        if (
            difflib.SequenceMatcher(None, whole_new, _normalize_sentence(prior)).ratio()
            > _SIMILARITY_THRESHOLD
        ):
            return True
    new_sentences = _qualifying_sentences(new_text)
    if not new_sentences:
        return False
    prior_sentences = [s for text in prior_texts for s in _qualifying_sentences(text)]
    if not prior_sentences:
        return False
    return any(
        difflib.SequenceMatcher(None, s, prior).ratio() >= _PER_SENTENCE_ECHO_THRESHOLD
        for s in new_sentences
        for prior in prior_sentences
    )


def _strip_echoed_sentences(new_text: str, history: list[HistoryRecord]) -> str:
    prior_sentences = [
        s
        for rec in history
        if rec.content_type == "narration"
        for s in _qualifying_sentences(rec.content)
    ]
    if not prior_sentences:
        return new_text
    parts = _split_sentences(_STRIP_SPLIT, new_text)
    kept: list[str] = []
    for part in parts:
        norm = _normalize_sentence(part)
        if len(norm) >= _MIN_SENTENCE_CHARS and any(
            difflib.SequenceMatcher(None, norm, prior).ratio() >= _PER_SENTENCE_ECHO_THRESHOLD
            for prior in prior_sentences
        ):
            continue
        kept.append(part)
    return " ".join(p.strip() for p in kept if p.strip()).strip()


def _offstage_name_patterns(
    scene: Scene,
    characters: dict[ActorId, Character],
    viewers: frozenset[ActorId],
) -> list[re.Pattern[str]]:
    on_stage = [_canonical_name(cid, characters) for cid in viewers]
    patterns: list[re.Pattern[str]] = []
    for cid in scene.present_characters:
        if cid == "Player" or cid in viewers or cid not in characters:
            continue
        name = _canonical_name(cid, characters).strip()
        parts = name.split()
        if not parts or len(name) < 3:
            continue
        if len(parts) > 1:
            body = r"\s+".join(re.escape(token) for token in parts)
            pattern = re.compile(rf"\b{body}\b", re.IGNORECASE)
        else:
            pattern = re.compile(rf"\b{re.escape(parts[0])}\b")
        if any(pattern.search(other) for other in on_stage):
            continue
        patterns.append(pattern)
    return patterns


def _strip_offstage_actors(
    text: str,
    scene: Scene,
    characters: dict[ActorId, Character],
    viewers: frozenset[ActorId],
) -> str:
    patterns = _offstage_name_patterns(scene, characters, viewers)
    if not patterns:
        return text
    parts = _split_sentences(_STRIP_SPLIT, text)
    kept = [part for part in parts if not any(p.search(part) for p in patterns)]
    if len(kept) == len(parts):
        return text
    return " ".join(part.strip() for part in kept if part.strip()).strip()


def _read_narration(output_admitted: ObjectOutput | ValueOutput) -> str:
    if not isinstance(output_admitted.value, dict):
        return ""
    raw = output_admitted.value.get("narration")
    return raw.strip() if isinstance(raw, str) else ""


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
            raise RuntimeError(f"Prose-render step requires stage {stage}")

    def build_request(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Prose render requires input")
        visible_history = visible_prose_history(initial.history, initial.viewers)
        trimmed = _trim_records(visible_history, initial.context_max, int(initial.output_tokens))
        cluster = compute_clusters(ClusterInput(initial.scene, initial.characters, initial.viewers))
        stage_scope = cluster.perceptible_cast
        if initial.staging_viewers is not None:
            stage_scope = stage_scope & initial.staging_viewers
        body_scope = (
            compute_clusters(
                ClusterInput(initial.scene, initial.characters, initial.viewers)
            ).visible_body_cast
            & stage_scope
        )
        cast_lines = [
            f"  {char.mind.name}: {char.body.physical_description[:200]} | "
            f"wearing: {char.body.outfit[:120]}"
            for cid, char in initial.characters.items()
            if cid in body_scope
        ]
        transcript = [
            f"  {_canonical_name(rec.speaker, initial.characters)} "
            f"[{rec.content_type}]: {_transcript_content(rec, initial.characters)}"
            for rec in trimmed
        ] or ["  (story opening)"]
        scoped_events = visible_prose_events(initial.events, initial.viewers)
        event_lines = [
            f"  - ({ev.kind}) {_stage_event_content(ev, initial.characters)}"
            for ev in scoped_events
            if ev.kind != "audible_speech"
        ] or ["  - Nothing new happens; render a short atmospheric beat."]
        staging = _staging_lines(initial.scene, initial.characters, stage_scope)
        staging_block = "\n".join(staging) + "\n\n" if staging else ""
        blocking_lines = _blocking_lines(initial.blocking or {}, initial.characters, body_scope)
        blocking_block = "\n".join(blocking_lines) + "\n\n" if blocking_lines else ""
        roster = ", ".join(sorted(_canonical_name(cid, initial.characters) for cid in stage_scope))
        roster_block = (
            "IN THIS VIEW (the only people whose PRESENT actions you may narrate; "
            "others may be remembered as past events, never shown acting now):\n"
            f"  {roster}\n\n"
        )
        user = (
            f"SCENE: {initial.scene.location} | {initial.scene.time_of_day}\n"
            f"PHYSICAL FACTS: {json.dumps(initial.scene.physical_facts, ensure_ascii=False)}\n"
            "CAST (visible appearance only):\n"
            + "\n".join(cast_lines)
            + "\n\n"
            + roster_block
            + staging_block
            + blocking_block
            + "READER TRANSCRIPT (oldest to newest):\n"
            + "\n".join(transcript)
            + "\n\n"
            + "CONFIRMED EVENTS OF THIS BEAT (narrate exactly these):\n"
            + "\n".join(event_lines)
        )
        min_line = (
            f"- Narrate at least {int(initial.min_words)} words; a beat deserves full paragraphs.\n"
        )
        system = PROSE_SYSTEM + min_line
        self.container.visible_history = visible_history
        self.container.request = ModelInput(
            Fresh(
                (Message("system", system), Message("user", user)),
                JsonSchema(SchemaName("prose_narration"), decode_schema(_PROSE_SCHEMA)),
                initial.output_tokens,
            ),
            Observation(initial.session_id, initial.turn_number, AGENT, "", None),
            2,
        )
        self.container.stage = "request"
        return self

    async def call_with_repetition_guard(self, *, call: ModelCall) -> Self:
        self._require("request")
        visible_history, request = self.container.visible_history, self.container.request
        if visible_history is None or request is None:
            raise RuntimeError("Prose render call requires prepared request")
        output = await call(request)
        admitted = output.exchange.admitted
        narration = (
            _read_narration(admitted) if isinstance(admitted, (ObjectOutput, ValueOutput)) else ""
        )
        if _repeats_prior_narration(narration, visible_history):
            retry_request = replace(
                request,
                request=replace(
                    request.request,
                    messages=(*request.request.messages, Message("user", REPETITION_CORRECTION)),
                ),
                observation=replace(request.observation, guard_retry="repetition"),
            )
            output = await call(retry_request)
            admitted = output.exchange.admitted
            narration = (
                _read_narration(admitted)
                if isinstance(admitted, (ObjectOutput, ValueOutput))
                else ""
            )
            if _repeats_prior_narration(narration, visible_history):
                narration = _strip_echoed_sentences(narration, visible_history)
        self.container.output = output
        self.container.narration = narration
        self.container.stage = "called"
        return self

    def sanitize_output(self) -> Self:
        self._require("called")
        initial, narration = self.container.input, self.container.narration
        if initial is None or narration is None:
            raise RuntimeError("Prose sanitization requires rendered narration")
        stage_scope = (
            initial.staging_viewers if initial.staging_viewers is not None else initial.viewers
        )
        if stage_scope is not None:
            narration = _strip_offstage_actors(
                narration, initial.scene, initial.characters, stage_scope
            )
        self.container.narration = _normalize_dashes(narration)
        self.container.stage = "normalized"
        return self

    def materialize(self) -> str:
        self._require("normalized")
        if self.container.narration is None:
            raise RuntimeError("Prose render has not completed normalization")
        return self.container.narration
