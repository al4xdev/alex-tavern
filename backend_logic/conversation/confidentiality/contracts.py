from dataclasses import dataclass

from backend_logic.sessions.state.history import InputHistory
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene

REDACTION_MARKER = "[indistinct]"


@dataclass(frozen=True, repr=False)
class ThoughtSecrets:
    history: InputHistory
    characters: dict[ActorId, Character]
    scene: Scene


@dataclass(frozen=True, repr=False)
class WhisperSecrets:
    history: InputHistory
    viewer_id: ActorId
    characters: dict[ActorId, Character]
    scene: Scene


@dataclass(frozen=True, repr=False)
class SceneFactSecrets:
    history: InputHistory
    characters: dict[ActorId, Character]
    scene: Scene


@dataclass(frozen=True, repr=False)
class ExposedSecrets:
    history: InputHistory
    speaker_id: ActorId
    exposed_ids: frozenset[ActorId]
    characters: dict[ActorId, Character]
    scene: Scene


@dataclass(frozen=True, repr=False)
class Redact:
    text: str
    secrets: frozenset[str]


type Input = ThoughtSecrets | WhisperSecrets | SceneFactSecrets | ExposedSecrets | Redact


@dataclass(frozen=True, repr=False)
class Output:
    tokens: frozenset[str]
    text: str
