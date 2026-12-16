import re
from typing import Self

from backend_logic.sessions.state.history import HistoryRecord, InputHistory
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene

from .container import Container, Stage
from .contracts import (
    REDACTION_MARKER,
    ExposedSecrets,
    Input,
    Output,
    Redact,
    SceneFactSecrets,
    ThoughtSecrets,
    WhisperSecrets,
)

_WORD_RE = re.compile(r"\w+")
_PAYLOAD_WINDOW = 7
_SENTENCE_END = frozenset(".!?\n\u2026")
_SKIP_BEFORE = frozenset(" \t\r\"'\u201c\u201d\u2018\u2019\u00ab\u00bb()[]")


def _tokens(text: str) -> set[str]:
    return {match.group().casefold() for match in _WORD_RE.finditer(text)}


def _is_rare(token: str) -> bool:
    return len(token) >= 4 or any(ch.isdigit() for ch in token)


def _sentence_initial(text: str, start: int) -> bool:
    index = start - 1
    while index >= 0 and text[index] in _SKIP_BEFORE:
        index -= 1
    return index < 0 or text[index] in _SENTENCE_END


def _is_anchor(token: str, sentence_initial: bool) -> bool:
    if any(ch.isdigit() for ch in token):
        return True
    if len(token) >= 2 and token.isupper():
        return True
    return token[:1].isupper() and not sentence_initial


def _payload_tokens(text: str) -> set[str]:
    matches = list(_WORD_RE.finditer(text))
    anchor_positions = [
        position
        for position, match in enumerate(matches)
        if _is_anchor(match.group(), _sentence_initial(text, match.start()))
    ]
    if not anchor_positions:
        return set()
    payload: set[str] = set()
    for position, match in enumerate(matches):
        token = match.group()
        if not _is_rare(token):
            continue
        if any(abs(position - anchor) <= _PAYLOAD_WINDOW for anchor in anchor_positions):
            payload.add(token.casefold())
    return payload


def _record_visible_to(record: HistoryRecord, viewer_id: ActorId) -> bool:
    if record.audience is None:
        return True
    return viewer_id in record.audience or record.speaker == viewer_id


def _flat_records(history: InputHistory) -> list[HistoryRecord]:
    return [record for item in history.inputs for record in item.records]


def _known_tokens(
    history: InputHistory,
    viewer_id: ActorId,
    characters: dict[ActorId, Character],
    scene: Scene,
) -> set[str]:
    known: set[str] = set()
    for rec in _flat_records(history):
        if rec.content_type == "narration":
            continue
        if rec.content_type == "thought" and rec.speaker != viewer_id:
            continue
        if rec.audience is not None and not _record_visible_to(rec, viewer_id):
            continue
        known |= _tokens(rec.content)
    for cid, character in characters.items():
        known |= _tokens(cid)
        known |= _tokens(character.mind.name)
    known |= _tokens(scene.location)
    known |= _tokens(scene.time_of_day)
    for key, value in scene.physical_facts.items():
        known |= _tokens(str(key))
        known |= _tokens(str(value))
    return known


def _hidden_whisper_tokens(
    history: InputHistory,
    viewer_id: ActorId,
    characters: dict[ActorId, Character],
    scene: Scene,
) -> set[str]:
    hidden = [
        rec
        for rec in _flat_records(history)
        if rec.audience is not None
        and rec.audience_origin == "whisper"
        and rec.content_type != "thought"
        and not _record_visible_to(rec, viewer_id)
    ]
    if not hidden:
        return set()
    known = _known_tokens(history, viewer_id, characters, scene)
    secret: set[str] = set()
    for rec in hidden:
        secret |= {token for token in _payload_tokens(rec.content) if token not in known}
    return secret


def _hidden_thought_tokens(
    history: InputHistory,
    characters: dict[ActorId, Character],
    scene: Scene,
) -> set[str]:
    records = _flat_records(history)
    thoughts = [rec for rec in records if rec.content_type == "thought"]
    if not thoughts:
        return set()
    known: set[str] = set()
    for rec in records:
        if rec.content_type in ("thought", "narration"):
            continue
        known |= _tokens(rec.content)
    for cid, character in characters.items():
        known |= _tokens(cid)
        known |= _tokens(character.mind.name)
    known |= _tokens(scene.location)
    known |= _tokens(scene.time_of_day)
    for key, value in scene.physical_facts.items():
        known |= _tokens(str(key))
        known |= _tokens(str(value))
    secret: set[str] = set()
    for rec in thoughts:
        secret |= {token for token in _payload_tokens(rec.content) if token not in known}
    return secret


def _scene_fact_secret_tokens(
    history: InputHistory,
    characters: dict[ActorId, Character],
    scene: Scene,
) -> set[str]:
    secret = _hidden_thought_tokens(history, characters, scene)
    for viewer_id in scene.present_characters:
        if viewer_id != "Player" and viewer_id in characters:
            secret |= _hidden_whisper_tokens(history, viewer_id, characters, scene)
    return secret


def _secret_tokens_exposed_to(
    history: InputHistory,
    speaker_id: ActorId,
    exposed_ids: frozenset[ActorId],
    characters: dict[ActorId, Character],
    scene: Scene,
) -> set[str]:
    def cover(rec: HistoryRecord) -> set[str]:
        covered: set[str] = set(rec.audience or ())
        if rec.speaker != "Narrator":
            covered.add(rec.speaker)
        return covered

    confidential = [
        rec
        for rec in _flat_records(history)
        if rec.audience is not None
        and rec.audience_origin == "whisper"
        and rec.content_type != "thought"
        and _record_visible_to(rec, speaker_id)
        and not exposed_ids <= cover(rec)
    ]
    if not confidential:
        return set()
    outsider_known: set[str] | None = None
    for exposed_id in exposed_ids:
        listener_known = _known_tokens(history, exposed_id, characters, scene)
        outsider_known = (
            listener_known if outsider_known is None else outsider_known & listener_known
        )
    known = outsider_known or set()
    secret: set[str] = set()
    for rec in confidential:
        secret |= {token for token in _payload_tokens(rec.content) if token not in known}
    return secret


def _redact(text: str, secret: frozenset[str]) -> str:
    if not text or not secret:
        return text
    pattern = re.compile(
        r"\b(?:" + "|".join(re.escape(token) for token in sorted(secret)) + r")\b",
        re.IGNORECASE,
    )
    redacted = pattern.sub(REDACTION_MARKER, text)
    marker = re.escape(REDACTION_MARKER)
    return re.sub(rf"{marker}(?:[\s\-,;:/.]*{marker})+", REDACTION_MARKER, redacted)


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
            raise RuntimeError(f"Confidentiality step requires stage {stage}")

    def resolve(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Confidentiality step requires input")
        match initial:
            case ThoughtSecrets(history, characters, scene):
                tokens = frozenset(_hidden_thought_tokens(history, characters, scene))
                self.container.output = Output(tokens, "")
            case WhisperSecrets(history, viewer_id, characters, scene):
                tokens = frozenset(_hidden_whisper_tokens(history, viewer_id, characters, scene))
                self.container.output = Output(tokens, "")
            case SceneFactSecrets(history, characters, scene):
                tokens = frozenset(_scene_fact_secret_tokens(history, characters, scene))
                self.container.output = Output(tokens, "")
            case ExposedSecrets(history, speaker_id, exposed_ids, characters, scene):
                tokens = frozenset(
                    _secret_tokens_exposed_to(history, speaker_id, exposed_ids, characters, scene)
                )
                self.container.output = Output(tokens, "")
            case Redact(text, secrets):
                self.container.output = Output(secrets, _redact(text, secrets))
        self.container.stage = "resolved"
        return self

    def materialize(self) -> Output:
        self._require("resolved")
        if self.container.output is None:
            raise RuntimeError("Confidentiality resolution has not completed")
        return self.container.output
