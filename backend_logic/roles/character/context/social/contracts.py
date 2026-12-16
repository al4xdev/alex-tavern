from dataclasses import dataclass
from typing import Literal

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.disposition import Disposition
from backend_logic.world.characters.perspective import PersonView
from backend_logic.world.scene.audience.contracts import Audience
from backend_logic.world.scene.contracts import Scene

type Trust = Literal["desconfiado", "cauteloso", "neutro", "confiante", "devotado"]
type Warmth = Literal["hostil", "frio", "neutro", "caloroso", "afetuoso"]


@dataclass(frozen=True, repr=False)
class Input:
    """Caller holds the operation lock, supplies ONLY viewer's identities/outgoing dyads.

    Private canonical scene is used solely for presence and directed hearing; no
    body/facts/other minds become the View. Production callers have a real scene.
    requested_audience is an explicitly chosen outgoing channel, NOT raw incoming
    turn routing or an implicit whisper-thread inheritance rule. Its producer must
    establish the original visibility grant; this projection cannot prove provenance.
    Empty is a valid lower-level private scope, not public submission admission.
    No controlled actor parameter, implicit author addition or control-first ordering.
    """

    viewer_id: ActorId
    canonical_names: dict[ActorId, str]
    people: dict[ActorId, PersonView]
    scene: Scene
    dyads: dict[ActorId, dict[str, Disposition]]
    requested_audience: tuple[ActorId, ...] | None


@dataclass(frozen=True)
class Stance:
    label: str
    trust: Trust | None
    warmth: Warmth | None


@dataclass(frozen=True, repr=False)
class View:
    # Hearing is NOT sight, co-location, or proof that these actors can hear the viewer.
    perceivable: tuple[str, ...]
    stances: tuple[Stance, ...]
    confidants: tuple[str, ...] | None


@dataclass(frozen=True, repr=False)
class Output:
    view: View
    # Private routing only. Never serialize the complete Output as a prompt.
    audience: Audience
