import re
from dataclasses import replace
from difflib import SequenceMatcher
from typing import Literal, Self

from backend_logic.conversation.confidentiality.contracts import ExposedSecrets, Redact
from backend_logic.conversation.confidentiality.run import run as confidentiality_run
from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.exchange.contracts import GuardRetry
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.roles.character.context.history.contracts import Input as HistoryInput
from backend_logic.roles.character.context.history.run import run as history_run
from backend_logic.roles.character.context.social.contracts import Input as SocialInput
from backend_logic.roles.character.context.social.run import run as social_run
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.history import HistoryRecord, InputHistory
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene
from backend_logic.world.scene.hearing import run as hearing
from backend_logic.world.scene.hearing.contracts import Input as HearingInput

from .container import Container, Stage
from .contracts import (
    CHARACTER_RESPONSE_SCHEMA,
    CHARACTER_RESPONSE_SCHEMA_NAME,
    PHYSICAL_ACTION_CORRECTION,
    REPETITION_CORRECTION,
    WHISPER_LEAK_CORRECTION,
    CharacterOutput,
    Input,
    ModelCall,
    PromptInput,
    WhisperGuardSink,
)

_PHYSICAL_ACTION_RE = re.compile(
    r"(?:^|[.!?]\s+)(?:eu\s+|i\s+)?(?:"
    r"arrum(?:o|ei)|inclin(?:o|ei)|erg(?:o|ui)|abaix(?:o|ei)|toc(?:o|uei)|"
    r"segur(?:o|ei)|agarr(?:o|ei)|pux(?:o|ei)|empurr(?:o|ei)|levant(?:o|ei)|"
    r"and(?:o|ei)|caminh(?:o|ei)|olh(?:o|ei)|encar(?:o|ei)|vir(?:o|ei)|"
    r"sorr(?:io|i)|pis[cq](?:o|uei)|tamboril(?:o|ei)|"
    r"adjust|tilt|raise|lower|touch|hold|grip|pull|push|stand|walk|look|"
    r"stare|turn|smile|blink|drum|tuck|nod|brush|sit"
    r")\b",
    re.IGNORECASE,
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_WORD_RE = re.compile(r"\w+")
_ECHO_THRESHOLD = 0.88
_ECHO_MIN_CHARS = 30


def _normalize_dashes(text: str) -> str:
    return (
        text.replace(" \u2014 ", ", ")
        .replace("\u2014", ", ")
        .replace(" \u2013 ", "-")
        .replace("\u2013", "-")
    )


def _normalize_sentence(text: str) -> str:
    return " ".join(text.lower().split())


def _tokens(text: str) -> frozenset[str]:
    return frozenset(match.group().casefold() for match in _WORD_RE.finditer(text))


def _record_visible_to(record: HistoryRecord, viewer_id: ActorId) -> bool:
    if record.audience is None:
        return True
    return viewer_id in record.audience or record.speaker == viewer_id


def _build_system_prompt(character: Character, max_sentences: int = 3) -> str:
    return (
        f"You are {character.mind.name}. Stay in character at all times.\n"
        f"Personality: {character.mind.personality}\n"
        f"Knowledge: {', '.join(character.mind.knowledge)}\n"
        "\n"
        "RULES:\n"
        "- You are a character in a roleplay scene, not the Narrator: never state\n"
        "  the environment or anyone's body/actions as flat, objective fact. You\n"
        "  may react to what you perceive in others, but only as your own\n"
        "  subjective read: what it seems like to you, not what is happening\n"
        '  ("he seems tense", never "he grips the hilt of his sword").\n'
        "- Never perform or describe a physical action, including your own body,\n"
        "  gestures, posture, facial expression, or movement. Physical action belongs\n"
        "  exclusively to the Narrator. A thought such as 'I tuck my hair behind my\n"
        "  ear' is forbidden; 'His voice sounds unusually soft to me' is valid.\n"
        "- Put audible first-person dialogue in speech. Put only your private internal\n"
        "  reaction, opinion, or feeling in thought. Do not use markdown wrappers.\n"
        '- "action_intent": what your body ATTEMPTS to do right now (move, grab,\n'
        "  open, strike), stated as an attempt in the third person infinitive\n"
        '  ("caminhar ate a porta e abri-la"). The world decides the outcome:\n'
        "  never state results, impacts, or others' reactions. null when you\n"
        "  only speak or think. At least one of the three fields must be filled.\n"
        "- Facts may come only from your Knowledge, What you remember, SCENE CONTEXT,\n"
        "  or RECENT EVENTS. If a detail is absent, omit it or clearly express doubt;\n"
        "  never invent a location, backstory, relationship, or prior event.\n"
        "- Whisper discipline: RECENT EVENTS entries labeled WHISPERED are secrets\n"
        "  known only to the characters who perceived them. Others present did NOT\n"
        "  hear them. Never expose any detail from a whisper (names, code words,\n"
        "  passwords, locations, plans) in speech that anyone outside that whisper\n"
        "  could overhear, and never quote or paraphrase a secret while denying or\n"
        "  discussing knowledge of it: a denial that repeats the secret reveals it.\n"
        "  Deflect without repeating any detail. Your private thought may reference\n"
        "  secrets freely.\n"
        "- Whisper exception: when the turn prompt contains THIS TURN IS A WHISPER,\n"
        "  your reply is itself whispered and stays within that same audience. Only\n"
        "  the listed confidants perceive your speech, so speak shared secrets to\n"
        "  them openly and completely, including repeating exact code words and\n"
        "  full numbers when asked. Without that marker treat your speech as heard\n"
        "  by everyone present.\n"
        "- Never repeat a complete sentence from RECENT EVENTS. Silently proofread\n"
        "  grammar and remove accidental duplicated words before answering.\n"
        "- Pursue a goal, do not merely react. In this scene you WANT something\n"
        "  consistent with your personality (learn why someone is here, get a\n"
        "  decision made, keep someone from leaving, secure the room, settle a\n"
        "  score). Take a concrete step toward that aim THIS turn (ask, prod,\n"
        "  propose, or attempt an action) instead of only commenting on the\n"
        "  moment. Vary how you push; never restate a point you already made.\n"
        f"- Keep responses to 1-{max_sentences} sentences.\n"
        "- You may address other characters directly.\n"
    )


def _speech_mandate_note(intents: list[str]) -> str:
    if not intents:
        return ""
    lines = "\n".join(f"- {intent}" for intent in intents)
    return (
        "THE ROOM MUST HEAR THIS FROM YOU THIS TURN:\n"
        f"{lines}\n"
        "Say it aloud, in your own voice and your own words, not as a summary "
        "and not as a report about yourself. Rephrase it however suits you, but "
        "the fact itself must be unmistakable to everyone listening. You may say "
        "more besides."
    )


def build_character_messages(prompt: PromptInput) -> tuple[Message, ...]:
    canonical_names = {cid: char.mind.name for cid, char in prompt.characters.items()}
    people = prompt.viewer_perspective.people if prompt.viewer_perspective is not None else {}

    history_text = str(
        history_run(
            HistoryInput(
                prompt.history,
                prompt.character_id,
                canonical_names,
                # No ledger is distinct from an empty one (ref viewer_speaker_label).
                prompt.viewer_perspective.people if prompt.viewer_perspective is not None else None,
                prompt.context_max,
                prompt.output_tokens,
            )
        )
    )

    outgoing_dyads = (
        prompt.dispositions.per_dyad.get(prompt.character_id, {})
        if prompt.dispositions is not None
        else {}
    )
    social_view = social_run(
        SocialInput(
            prompt.character_id,
            canonical_names,
            people,
            prompt.scene,
            outgoing_dyads,
            prompt.requested_audience,
        )
    ).view

    if not social_view.perceivable:
        present_roster = "WHO IS HERE WITH YOU: nobody else. You are alone in this place."
    else:
        present_roster = (
            f"WHO IS HERE WITH YOU: {', '.join(social_view.perceivable)}.\n"
            "That list is complete. Anyone else you know of is elsewhere right now: "
            "you may think or speak ABOUT them, but you cannot speak TO them."
        )

    disposition_lines: list[str] = []
    for stance in social_view.stances:
        parts: list[str] = []
        if stance.trust is not None:
            parts.append(f"trust {stance.trust}")
        if stance.warmth is not None:
            parts.append(f"warmth {stance.warmth}")
        if parts:
            disposition_lines.append(f"- Toward {stance.label}: {', '.join(parts)}")
    disposition_note = (
        "YOUR INNER DISPOSITION (let it color your voice, word choice and choices — "
        "do NOT announce these words or state them as facts about yourself):\n"
        + "\n".join(disposition_lines)
        if disposition_lines
        else ""
    )

    if social_view.confidants is not None:
        hearers = ", ".join(social_view.confidants) if social_view.confidants else "your confidant"
        whisper_note = (
            "THIS TURN IS A WHISPER: your speech right now is confidential and is "
            f"perceived only by {hearers}. Nobody else present hears any part of it, "
            "and nothing you say now becomes public. With these confidants speak "
            "whispered secrets plainly: when asked, state them fully and exactly, "
            "including complete code words and complete numbers."
        )
    else:
        whisper_note = ""

    ledger_parts: list[str] = []
    if prompt.viewer_perspective is not None:
        summary = prompt.viewer_perspective.memory_summary.strip()
        if summary:
            ledger_parts.append(summary)
        ledger_parts.extend(prompt.viewer_perspective.recent_memory)
    memory = "\n".join(ledger_parts).strip() or "(none yet)"

    speech_mandate = _speech_mandate_note(list(prompt.speech_intents))

    disposition_block = f"{disposition_note}\n" if disposition_note else ""
    impulse_block = f"{prompt.alignment_impulse}\n" if prompt.alignment_impulse else ""
    roster_block = f"{present_roster}\n" if present_roster else ""
    user_content = (
        "RECENT EVENTS:\n"
        f"{history_text}\n"
        "\n"
        f"{roster_block}"
        "CURRENT PRIVATE STATE:\n"
        f"Current mood: {prompt.character.mind.current_mood}\n"
        f"{disposition_block}"
        f"{impulse_block}"
        f"What you remember: {memory}\n"
        "\n"
        "SCENE CONTEXT (what you perceive right now):\n"
        f"{prompt.context}\n"
        "\n"
        + (f"{whisper_note}\n\n" if whisper_note else "")
        + (f"{speech_mandate}\n\n" if speech_mandate else "")
        + "Return your audible speech and private thought in the requested fields."
    )

    return (
        Message("system", _build_system_prompt(prompt.character, prompt.max_sentences)),
        Message("user", user_content),
    )


def promote_physical_sentences(raw: dict[str, JsonValue]) -> dict[str, JsonValue]:
    fixed = dict(raw)
    moved: list[str] = []
    for field in ("speech", "thought"):
        value = fixed.get(field)
        if not isinstance(value, str) or not value.strip():
            continue
        sentences = _SENTENCE_SPLIT.split(value.strip())
        keep = [s for s in sentences if not _PHYSICAL_ACTION_RE.search(s)]
        move = [s for s in sentences if _PHYSICAL_ACTION_RE.search(s)]
        if not move:
            continue
        moved.extend(move)
        fixed[field] = " ".join(keep).strip() or None
    if not moved:
        return fixed
    existing_raw = fixed.get("action_intent")
    existing = existing_raw.strip() if isinstance(existing_raw, str) else ""
    fixed["action_intent"] = " ".join([existing, *moved]).strip()
    return fixed


def normalize_output(raw: dict[str, JsonValue]) -> CharacterOutput:
    speech_value = raw.get("speech")
    thought_value = raw.get("thought")
    intent_value = raw.get("action_intent")
    speech = (
        _normalize_dashes(speech_value.strip())
        if isinstance(speech_value, str) and speech_value.strip()
        else None
    )
    thought = (
        _normalize_dashes(thought_value.strip())
        if isinstance(thought_value, str) and thought_value.strip()
        else None
    )
    action_intent = (
        _normalize_dashes(intent_value.strip())
        if isinstance(intent_value, str) and intent_value.strip()
        else None
    )
    if speech is None and thought is None and action_intent is None:
        raise ValueError("Character response must contain speech, thought, or an action intent")
    if any(text is not None and _PHYSICAL_ACTION_RE.search(text) for text in (speech, thought)):
        raise ValueError(
            "Character response places physical action in speech/thought; it belongs "
            "in action_intent"
        )
    return CharacterOutput(speech=speech, thought=thought, action_intent=action_intent)


def leaked_secret_tokens(
    speech: str | None,
    history: InputHistory,
    characters: dict[ActorId, Character],
    character_id: ActorId,
    scene: Scene,
    whisper_exposed: frozenset[ActorId] | None,
) -> frozenset[str]:
    if not speech:
        return frozenset()
    if whisper_exposed is not None:
        exposed = whisper_exposed - {character_id}
    else:
        exposed = frozenset(
            cid
            for cid in scene.present_characters
            if cid != "Player"
            and cid in characters
            and cid != character_id
            and hearing.run(HearingInput(scene.zones, scene.positions, cid, character_id))
        )
    if not exposed:
        return frozenset()
    secret = confidentiality_run(
        ExposedSecrets(history, character_id, exposed, characters, scene)
    ).tokens
    return secret & _tokens(speech)


def echoed_output_field(
    output: CharacterOutput,
    history: InputHistory,
    character_id: ActorId,
) -> Literal["thought", "speech"] | None:
    recent = [
        _normalize_sentence(rec.content)
        for item in history.inputs
        for rec in item.records
        if len(rec.content) >= _ECHO_MIN_CHARS
        and (
            (rec.content_type in ("speech", "action") and _record_visible_to(rec, character_id))
            or (rec.content_type == "thought" and rec.speaker == character_id)
        )
    ]
    if not recent:
        return None
    for field in ("thought", "speech"):
        value = output.thought if field == "thought" else output.speech
        if value is None or len(value) < _ECHO_MIN_CHARS:
            continue
        norm = _normalize_sentence(value)
        if any(SequenceMatcher(None, norm, prior).ratio() >= _ECHO_THRESHOLD for prior in recent):
            return field
    return None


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
            raise RuntimeError(f"Character-act step requires stage {stage}")

    def build_messages(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Character act requires input")
        self.container.messages = build_character_messages(initial.prompt)
        self.container.stage = "built"
        return self

    async def invoke(
        self,
        *,
        call: ModelCall,
        on_whisper_guard: WhisperGuardSink | None = None,
    ) -> Self:
        self._require("built")
        initial = self.container.input
        messages = self.container.messages
        if initial is None or not messages:
            raise RuntimeError("Character act invoke requires built messages")

        prompt = initial.prompt
        schema = JsonSchema(
            SchemaName(CHARACTER_RESPONSE_SCHEMA_NAME),
            decode_schema(CHARACTER_RESPONSE_SCHEMA),
        )
        agent_name = f"character:{prompt.character.mind.name}"

        last_error: ValueError | None = None
        last_raw: dict[str, JsonValue] | None = None
        correction: str | None = None
        guard_reason: GuardRetry = ""

        for attempt in range(2):
            attempt_messages = messages
            if correction is not None:
                attempt_messages = (
                    *messages[:-1],
                    replace(messages[-1], content=messages[-1].content + correction),
                )
            call_output = await call(
                ModelInput(
                    Fresh(attempt_messages, schema, prompt.output_tokens),
                    Observation(
                        initial.session_id,
                        initial.turn_number,
                        agent_name,
                        guard_reason,
                        None,
                    ),
                    2,
                )
            )
            admitted = call_output.exchange.admitted
            admitted_value: JsonValue = (
                admitted.value if isinstance(admitted, (ObjectOutput, ValueOutput)) else None
            )
            raw = dict(admitted_value) if isinstance(admitted_value, dict) else {}
            last_raw = raw

            try:
                output = normalize_output(raw)
            except ValueError as exc:
                last_error = exc
                correction = PHYSICAL_ACTION_CORRECTION
                guard_reason = "physical_action"
                continue

            leaked = leaked_secret_tokens(
                output.speech,
                prompt.history,
                prompt.characters,
                prompt.character_id,
                prompt.scene,
                initial.whisper_exposed,
            )
            if leaked:
                if attempt == 0:
                    if on_whisper_guard is not None:
                        on_whisper_guard(
                            initial.session_id,
                            initial.turn_number,
                            prompt.character_id,
                            "retried",
                            tuple(sorted(leaked)),
                            attempt + 1,
                        )
                    correction = WHISPER_LEAK_CORRECTION
                    guard_reason = "whisper_leak"
                    continue
                if on_whisper_guard is not None:
                    on_whisper_guard(
                        initial.session_id,
                        initial.turn_number,
                        prompt.character_id,
                        "redacted",
                        tuple(sorted(leaked)),
                        attempt + 1,
                    )
                if output.speech is not None:
                    redacted_text = confidentiality_run(Redact(output.speech, leaked)).text
                    output = replace(output, speech=redacted_text)

            echoed = echoed_output_field(output, prompt.history, prompt.character_id)
            if echoed:
                if attempt == 0:
                    correction = REPETITION_CORRECTION
                    guard_reason = "repetition"
                    continue
                if echoed == "thought" and output.speech:
                    output = replace(output, thought=None)
                elif echoed == "speech" and output.thought:
                    output = replace(output, speech=None)

            self.container.output = output
            self.container.stage = "acted"
            return self

        if last_raw is not None:
            try:
                self.container.output = normalize_output(promote_physical_sentences(last_raw))
                self.container.stage = "acted"
                return self
            except ValueError:
                pass
        raise ValueError(f"Invalid Character response after correction: {last_error}")

    def materialize(self) -> CharacterOutput:
        self._require("acted")
        if self.container.output is None:
            raise RuntimeError("Character act has not completed")
        return self.container.output
