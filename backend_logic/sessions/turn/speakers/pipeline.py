import asyncio
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Literal, Self

from backend_logic.conversation.confidentiality.contracts import Redact, WhisperSecrets
from backend_logic.conversation.confidentiality.run import run as run_confidentiality
from backend_logic.roles.character.act.contracts import (
    CharacterOutput,
    ModelCall,
    PromptInput,
    WhisperGuardSink,
)
from backend_logic.roles.character.act.contracts import (
    Input as ActInput,
)
from backend_logic.roles.character.act.run import run as character_act
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.characters.identity.text.contracts import Input as TextInput
from backend_logic.world.characters.identity.text.run import run as project_text
from backend_logic.world.characters.perspective import PersonView, Perspective
from backend_logic.world.perception.scope.contracts import ScopedEvent
from backend_logic.world.scene.audience import run as scene_audience
from backend_logic.world.scene.audience.contracts import Input as AudienceInput

from .container import Container, Stage
from .contracts import (
    AlignmentImpulseLookup,
    CharacterCallHook,
    CharacterOutputHook,
    Input,
    Output,
    PreparePerspective,
    SpeakerResponse,
    SpeechDropReason,
    SpeechDropSink,
    SpeechIntent,
)

_SPEECH_ECHO_THRESHOLD = 0.88
_SPEECH_ECHO_MIN_CHARS = 30
_SPEECH_ECHO_LOOKBACK_TURNS = 4

_ATTRIBUTION_FRAME = re.compile(r"^.{0,90}?[:—–-]\s*[\"'“‘](.+)[\"'”’]\s*$", re.S)
_INTERNAL_ID_RE = re.compile(r"\bC\d+\b")

_EN_MARKERS = frozenset(
    (
        "the", "and", "that", "with", "was", "were", "his", "her", "their", "they",
        "this", "there", "would", "could", "should", "which", "while", "from",
        "have", "has", "had", "been", "into", "about", "when", "what", "who",
        "will", "said", "says", "she", "he", "it", "of", "to", "in", "is", "are",
        "at", "on", "but", "not", "you", "your", "them", "then", "than",
    )
)  # fmt: skip
_PT_MARKERS = frozenset(
    (
        "que", "de", "da", "das", "dos", "não", "uma", "um", "para", "com", "por",
        "os", "se", "na", "nas", "nos", "ao", "aos", "ele", "ela", "eles", "elas",
        "seu", "sua", "seus", "suas", "mas", "como", "mais", "já", "ainda",
        "quando", "sobre", "pelo", "pela", "está", "estão", "é", "são", "foi",
        "ser", "ter", "tem", "isso", "essa", "esse", "esta", "este", "em", "o",
    )
)  # fmt: skip
_LANGUAGE_WORD_RE = re.compile(r"[a-zà-ÿ']+")
_LANGUAGE_FOREIGN_RATIO = 0.5
_LANGUAGE_MIN_MARKERS = 2

_INTENT_WORD_RE = re.compile(r"[a-zà-ÿ]+")
_INTENT_STOPWORDS = frozenset(
    (
        "que", "de", "da", "das", "dos", "nao", "uma", "para", "com", "por", "os",
        "as", "se", "na", "no", "nas", "nos", "ao", "aos", "ele", "ela", "eles",
        "elas", "seu", "sua", "seus", "suas", "mas", "como", "mais", "ja", "ainda",
        "quando", "sobre", "pelo", "pela", "esta", "estao", "ser", "ter", "tem",
        "isso", "essa", "esse", "este", "em", "sao", "foi", "voz", "alta", "diz",
        "disse", "fala", "falou", "anuncia", "anunciou", "comenta", "comentou",
        "responde", "respondeu", "pergunta", "perguntou", "afirma", "declara",
        "ordena", "avisa", "todos", "todas",
    )
)  # fmt: skip
_INTENT_CARRIED_RATIO = 0.15


def callable_speakers(
    state: SessionState, queue: tuple[ActorId | Literal["Narrator"], ...]
) -> tuple[ActorId, ...]:
    controlled = state.control.controlled_character_id
    speakers: list[ActorId] = []
    for speaker in queue:
        if speaker == controlled:
            break
        if speaker == "Narrator":
            continue
        if speaker not in state.characters or speaker not in state.scene.present_characters:
            continue
        speakers.append(speaker)
    return tuple(speakers)


def unframe_speech(text: str) -> str:
    """The quoted payload of an attribution frame, or the text unchanged."""
    match = _ATTRIBUTION_FRAME.match(text.strip())
    return match.group(1) if match else text


def comparable_text(text: str) -> str:
    """Normalized comparison key: payload only, accent- and case-folded."""
    decomposed = unicodedata.normalize("NFD", unframe_speech(text).casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.split())


def similar_text(left: str, right: str) -> float:
    """Similarity of two utterances, blind to attribution framing."""
    return SequenceMatcher(None, comparable_text(left), comparable_text(right)).ratio()


def _echoes_recent_speech(state: SessionState, subject: ActorId, spoken: str) -> bool:
    if len(spoken) < _SPEECH_ECHO_MIN_CHARS:
        return False
    turns = sorted({item.turn_number for item in state.history.inputs})
    recent_turns = set(turns[-_SPEECH_ECHO_LOOKBACK_TURNS:])
    for item in state.history.inputs:
        if item.turn_number not in recent_turns:
            continue
        for record in item.records:
            if record.content_type not in ("speech", "action") or record.speaker != subject:
                continue
            if similar_text(spoken, record.content) >= _SPEECH_ECHO_THRESHOLD:
                return True
    return False


def _leaks_internal_id(state: SessionState, spoken: str) -> bool:
    return any(match.group() in state.characters for match in _INTERNAL_ID_RE.finditer(spoken))


def _foreign_language(spoken: str, language: str) -> bool:
    if "portug" not in language.strip().lower():
        return False
    words = [match.group(0) for match in _LANGUAGE_WORD_RE.finditer(spoken.lower())]
    english = sum(1 for word in words if word in _EN_MARKERS)
    local = sum(1 for word in words if word in _PT_MARKERS)
    markers = english + local
    if markers < _LANGUAGE_MIN_MARKERS:
        return False
    return english / markers >= _LANGUAGE_FOREIGN_RATIO


def _is_own_speech_intent(event: ScopedEvent, viewer_id: ActorId) -> bool:
    return event.kind == "audible_speech" and event.subject == viewer_id


def _intent_words(text: str) -> set[str]:
    folded = unicodedata.normalize("NFD", text.lower())
    stripped = "".join(c for c in folded if unicodedata.category(c) != "Mn")
    return {
        word
        for match in _INTENT_WORD_RE.finditer(stripped)
        if len(word := match.group(0)) > 3 and word not in _INTENT_STOPWORDS
    }


def _carries_intent(spoken: str, intent: str) -> bool:
    wanted = _intent_words(intent)
    if not wanted:
        return True
    if not spoken.strip():
        return False
    shared = wanted & _intent_words(spoken)
    return len(shared) / len(wanted) >= _INTENT_CARRIED_RATIO


def _render_events_for_viewer(
    events: tuple[ScopedEvent, ...] | list[ScopedEvent],
    viewer_id: ActorId,
    characters: dict[ActorId, Character],
    perspective: Perspective | None,
) -> str:
    canonical_names = {cid: char.mind.name for cid, char in characters.items()}
    people: dict[ActorId, PersonView] = {}
    for actor in canonical_names:
        if actor == viewer_id:
            continue
        view = perspective.people.get(actor) if perspective is not None else None
        people[actor] = (
            PersonView(view.known_name, view.reference, view.source_turn)
            if view is not None
            else PersonView(None, "an unfamiliar person", 0)
        )
    lines: list[str] = []
    for event in events:
        if viewer_id not in event.witnesses and event.subject != viewer_id:
            continue
        lines.append(
            project_text(TextInput(event.content, canonical_names, people, viewer_id, "prose"))
        )
    return "\n".join(lines)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require(self, stage: Stage) -> None:
        if self.container.input is None:
            raise RuntimeError("Speakers pipeline input is required")
        if self.container.stage != stage:
            raise RuntimeError(
                f"Speakers pipeline stage {stage!r} required, got {self.container.stage!r}"
            )

    def admit_intents(self, *, on_speech_drop: SpeechDropSink | None = None) -> Self:
        self._require("empty")
        initial = self.container.input
        assert initial is not None
        state = initial.state
        if not state.history.inputs or state.history.inputs[-1].turn_number != initial.step:
            raise ValueError("Active turn input record must match step")

        self.container.callable_speakers = callable_speakers(state, initial.queue)
        pruned_events: list[ScopedEvent] = []
        admissible_intents: list[SpeechIntent] = []

        for event in initial.events:
            if event.kind != "audible_speech":
                pruned_events.append(event)
                continue
            spoken = event.content.strip()
            subject = event.subject
            if not spoken or subject == "Narrator" or subject not in state.characters:
                continue
            if subject == state.control.controlled_character_id:
                if on_speech_drop is not None:
                    on_speech_drop(state.session_id, initial.step, subject, "agency", spoken[:160])
                continue
            if _echoes_recent_speech(state, subject, spoken):
                if on_speech_drop is not None:
                    on_speech_drop(state.session_id, initial.step, subject, "echo", spoken[:160])
                continue
            if _leaks_internal_id(state, spoken):
                if on_speech_drop is not None:
                    on_speech_drop(
                        state.session_id, initial.step, subject, "internal_id", spoken[:160]
                    )
                continue
            if _foreign_language(spoken, initial.language):
                if on_speech_drop is not None:
                    on_speech_drop(
                        state.session_id, initial.step, subject, "foreign_language", spoken[:160]
                    )
                continue

            present_others: set[ActorId] = {
                cid
                for cid in state.scene.present_characters
                if cid != "Player" and cid in state.characters and cid != subject
            }
            witnesses: set[ActorId] = {w for w in event.witnesses if w in state.characters}
            heard_by: tuple[ActorId, ...] | None = (
                None if witnesses >= present_others else tuple(sorted(witnesses))
            )
            listeners = present_others if heard_by is None else set(heard_by)
            leaked = False
            for vid in listeners:
                secrets = run_confidentiality(
                    WhisperSecrets(state.history, vid, state.characters, state.scene)
                ).tokens
                if secrets and run_confidentiality(Redact(spoken, secrets)).text != spoken:
                    leaked = True
                    break
            if leaked:
                if on_speech_drop is not None:
                    on_speech_drop(
                        state.session_id, initial.step, subject, "whisper_leak", spoken[:160]
                    )
                continue

            admissible_intents.append(SpeechIntent(event, spoken, heard_by))
            pruned_events.append(event)

        self.container.pruned_events = tuple(pruned_events)
        self.container.admissible_intents = tuple(admissible_intents)
        self.container.stage = "admitted"
        return self

    async def run_queue(
        self,
        *,
        call: ModelCall,
        prepare_perspective: PreparePerspective | None = None,
        alignment_impulse: AlignmentImpulseLookup | None = None,
        character_call_hook: CharacterCallHook | None = None,
        character_output_hook: CharacterOutputHook | None = None,
        on_whisper_guard: WhisperGuardSink | None = None,
    ) -> Self:
        self._require("admitted")
        initial = self.container.input
        assert initial is not None
        state = initial.state

        intents_by_speaker: dict[ActorId, list[str]] = {}
        for intent in self.container.admissible_intents:
            subject = intent.event.subject
            if subject != "Narrator":
                intents_by_speaker.setdefault(subject, []).append(intent.spoken)

        present_actors: set[ActorId] = {
            cid
            for cid in state.scene.present_characters
            if cid != "Player" and cid in state.characters
        }

        for speaker in self.container.callable_speakers:
            reply_audience = (
                initial.turn_audience
                if (initial.turn_audience is not None and speaker in initial.turn_audience)
                else None
            )
            if prepare_perspective is not None:
                await prepare_perspective(speaker, initial.step)

            visible_events = [
                ev for ev in self.container.pruned_events if not _is_own_speech_intent(ev, speaker)
            ]
            ctx = _render_events_for_viewer(
                visible_events,
                speaker,
                state.characters,
                state.character_perspectives.get(speaker),
            )
            if not ctx.strip():
                ctx = (
                    "Nothing new reaches your senses right now; you are alone with your "
                    "current activity and thoughts."
                )

            secrets = run_confidentiality(
                WhisperSecrets(state.history, speaker, state.characters, state.scene)
            ).tokens
            if secrets:
                ctx = run_confidentiality(Redact(ctx, secrets)).text

            impulse = (
                await alignment_impulse(state, speaker, initial.step)
                if alignment_impulse is not None
                else ""
            )

            requested_audience: tuple[ActorId, ...] | None = None
            whisper_exposed: frozenset[ActorId] | None = None
            if reply_audience is not None:
                seen: set[ActorId] = set()
                merged: list[ActorId] = []
                for cid in (state.control.controlled_character_id, *reply_audience):
                    if cid in seen:
                        continue
                    if cid in present_actors or cid == speaker:
                        seen.add(cid)
                        merged.append(cid)
                requested_audience = tuple(merged)
                whisper_exposed = frozenset(reply_audience)

            act_input = ActInput(
                prompt=PromptInput(
                    character=state.characters[speaker],
                    character_id=speaker,
                    context=ctx,
                    history=state.history,
                    characters=state.characters,
                    scene=state.scene,
                    output_tokens=initial.output_tokens,
                    context_max=initial.context_max,
                    max_sentences=initial.max_sentences,
                    requested_audience=requested_audience,
                    viewer_perspective=state.character_perspectives.get(speaker),
                    dispositions=state.dispositions,
                    alignment_impulse=impulse,
                    speech_intents=tuple(intents_by_speaker.get(speaker, ())),
                ),
                session_id=state.session_id,
                turn_number=initial.step,
                whisper_exposed=whisper_exposed,
            )

            async def inner(bound_input: ActInput = act_input) -> CharacterOutput:
                return await character_act(
                    bound_input, call=call, on_whisper_guard=on_whisper_guard
                )

            if character_call_hook is not None:
                out = await character_call_hook(inner, state, speaker, initial.step)
            else:
                out = await inner()

            if character_output_hook is not None:
                out = await character_output_hook(out, state, speaker, initial.step)

            active_records = state.history.inputs[-1].records
            if out.thought:
                thought_rec = HistoryRecord(speaker, out.thought, "thought", False, None, "zone")
                active_records.append(thought_rec)
                self.container.records.append(thought_rec)
            # Ref runner._append_history 4314-4331: speech and action audiences are
            # recomputed from who can physically perceive the speaker's zone; an
            # inherited whisper audience is intersected with it, never widened.
            if out.speech:
                spoken_to = scene_audience.run(
                    AudienceInput(state.scene, tuple(state.characters), speaker, reply_audience)
                )
                speech_rec = HistoryRecord(
                    speaker,
                    out.speech,
                    "speech",
                    False,
                    None if spoken_to.recipients is None else list(spoken_to.recipients),
                    spoken_to.origin,
                )
                active_records.append(speech_rec)
                self.container.records.append(speech_rec)
            if out.action_intent:
                seen_by = scene_audience.run(
                    AudienceInput(state.scene, tuple(state.characters), speaker, None)
                )
                action_rec = HistoryRecord(
                    speaker,
                    out.action_intent,
                    "action",
                    False,
                    None if seen_by.recipients is None else list(seen_by.recipients),
                    seen_by.origin,
                )
                active_records.append(action_rec)
                self.container.records.append(action_rec)

            self.container.responses.append(
                SpeakerResponse(speaker, out.speech, out.thought, out.action_intent)
            )

        self.container.stage = "queued"
        return self

    async def resolve_intents(
        self,
        *,
        call: ModelCall,
        prepare_perspective: PreparePerspective | None = None,
        alignment_impulse: AlignmentImpulseLookup | None = None,
        on_whisper_guard: WhisperGuardSink | None = None,
        on_speech_drop: SpeechDropSink | None = None,
    ) -> Self:
        self._require("queued")
        initial = self.container.input
        assert initial is not None
        state = initial.state

        if not self.container.admissible_intents:
            self.container.stage = "resolved"
            return self

        owners = set(self.container.callable_speakers)
        spoken_by = {r.character_id: r.speech for r in self.container.responses if r.speech}

        pending: list[SpeechIntent] = []
        for intent in self.container.admissible_intents:
            subject = intent.event.subject
            if subject == "Narrator":
                continue
            if subject not in owners:
                pending.append(intent)
                continue
            if _carries_intent(spoken_by.get(subject, ""), intent.spoken):
                if on_speech_drop is not None:
                    on_speech_drop(
                        state.session_id,
                        initial.step,
                        subject,
                        "voiced_by_owner",
                        intent.spoken[:160],
                    )
                continue
            self._report_speech(
                state,
                subject,
                intent.spoken,
                intent.heard_by,
                "mandate_ignored",
                on_speech_drop,
                initial.step,
            )

        if pending:

            async def route_one(intent: SpeechIntent) -> str:
                subject = intent.event.subject
                if (
                    subject == "Narrator"
                    or subject not in state.characters
                    or subject not in state.scene.present_characters
                    or subject == state.control.controlled_character_id
                ):
                    return ""
                if prepare_perspective is not None:
                    await prepare_perspective(subject, initial.step)
                impulse = (
                    await alignment_impulse(state, subject, initial.step)
                    if alignment_impulse is not None
                    else ""
                )
                act_input = ActInput(
                    prompt=PromptInput(
                        character=state.characters[subject],
                        character_id=subject,
                        context="You are about to speak to the room; nothing else has changed.",
                        history=state.history,
                        characters=state.characters,
                        scene=state.scene,
                        output_tokens=initial.output_tokens,
                        context_max=initial.context_max,
                        max_sentences=initial.max_sentences,
                        requested_audience=None,
                        viewer_perspective=state.character_perspectives.get(subject),
                        dispositions=state.dispositions,
                        alignment_impulse=impulse,
                        speech_intents=(intent.spoken,),
                    ),
                    session_id=state.session_id,
                    turn_number=initial.step,
                    whisper_exposed=None,
                )
                out = await character_act(act_input, call=call, on_whisper_guard=on_whisper_guard)
                return out.speech or ""

            routed = await asyncio.gather(
                *(route_one(intent) for intent in pending),
                return_exceptions=True,
            )
            active_records = state.history.inputs[-1].records
            for intent, res in zip(pending, routed, strict=True):
                subject = intent.event.subject
                if subject == "Narrator":
                    continue
                if isinstance(res, BaseException) or not res:
                    self._report_speech(
                        state,
                        subject,
                        intent.spoken,
                        intent.heard_by,
                        "routing_failed",
                        on_speech_drop,
                        initial.step,
                    )
                    continue
                if not _carries_intent(res, intent.spoken):
                    self._report_speech(
                        state,
                        subject,
                        intent.spoken,
                        intent.heard_by,
                        "routed_intent_missing",
                        on_speech_drop,
                        initial.step,
                    )
                    continue
                routed_rec = HistoryRecord(
                    subject,
                    res,
                    "speech",
                    False,
                    None if intent.heard_by is None else list(intent.heard_by),
                    "zone",
                )
                active_records.append(routed_rec)
                self.container.records.append(routed_rec)

        self.container.stage = "resolved"
        return self

    def _report_speech(
        self,
        state: SessionState,
        subject: ActorId,
        spoken: str,
        heard_by: tuple[ActorId, ...] | None,
        reason: SpeechDropReason,
        on_speech_drop: SpeechDropSink | None,
        turn_number: int,
    ) -> None:
        if on_speech_drop is not None:
            on_speech_drop(state.session_id, turn_number, subject, reason, spoken[:160])
        narration_rec = HistoryRecord(
            "Narrator",
            spoken,
            "narration",
            False,
            None if heard_by is None else list(heard_by),
            "zone",
        )
        state.history.inputs[-1].records.append(narration_rec)
        self.container.records.append(narration_rec)

    def materialize(self) -> Output:
        self._require("resolved")
        return Output(
            self.container.callable_speakers,
            self.container.pruned_events,
            self.container.admissible_intents,
            self.container.responses,
            self.container.records,
        )
