from typing import Self

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import Character

from .container import Container, Stage
from .contracts import AGENT, SCHEMA_NAME, ImpulseKey, Input, Output

IMPULSES: dict[ImpulseKey, str] = {
    "bold": (
        "temerário — sinta um chamado a arriscar, a avançar sem hesitar, a confiar "
        "que a audácia resolve mais que a cautela"
    ),
    "cautious": (
        "cauteloso — sinta o peso do risco e a vontade de proteger, de não se "
        "precipitar nem arrastar os outros ao perigo"
    ),
    "warm": ("acolhedor — sinta abertura e generosidade para com quem está diante de você"),
    "hostile": (
        "hostil — sinta a guarda erguida, desconfiança e frieza para com quem está diante de você"
    ),
    "urgent": (
        "premido pelo tempo — sinta que hesitar custa caro, que o momento exige ação "
        "agora, não deliberação"
    ),
    "defiant": (
        "desafiador — sinta o impulso de contrariar, de romper a ordem ou a "
        "expectativa imposta sobre você"
    ),
}
IMPULSE_KEYS: tuple[ImpulseKey, ...] = (
    "bold",
    "cautious",
    "warm",
    "hostile",
    "urgent",
    "defiant",
    "none",
)
_IMPULSE_BY_KEY: dict[str, ImpulseKey] = {k: k for k in IMPULSE_KEYS}


def render_impulse(key: ImpulseKey) -> str:
    """Render an impulse enum key into the fixed character-facing line (or '')."""
    feeling = IMPULSES.get(key)
    if not feeling:
        return ""
    return (
        "SEU ÍMPETO INTERNO AGORA (deixe colorir sua escolha; não anuncie nem "
        f"explique isto): {feeling}."
    )


def build_alignment_messages(beat_intent: str, character: Character) -> tuple[Message, ...]:
    """Frame the private beat + a character for a blind, Director-side impulse pick."""
    system = (
        "You silently read a PRIVATE dramatic beat and one character. Pick the single "
        "inner impulse that would make THIS character CHOOSE to serve the beat on "
        "their own — an impulse that redirects a coherent person toward the dramatic "
        "need without anyone dictating their action. Output ONLY one enum key; never "
        "quote or describe the beat.\n"
        "Impulses: bold (dare, take the risk), cautious (protect, hold back), warm "
        "(open up, help), hostile (guard up, cold), urgent (act now, no deliberation), "
        "defiant (break the imposed order). Use `none` if this character needs no push.\n"
        "Guidance: Focus on the core dramatic ACTION required by the beat (e.g., splitting, "
        "exploring, risking) rather than passive threats mentioned in the text. Beats that "
        "require proactive risk-taking or splitting should favor `bold` or `urgent` "
        "over `cautious`.\n"
        "Choose the impulse that CAUSES the beat's desired resolution, not one that "
        "merely amplifies an action mentioned in its wording. If the beat requires "
        "stopping, containing, or preventing a reckless action, choose the braking "
        "impulse (usually `cautious`), not `bold`, `urgent`, or `defiant`.\n"
        'Return json: {"impulse": <key>}.'
    )
    user = (
        f"PRIVATE BEAT (never reveal): {beat_intent}\n"
        f"CHARACTER: {character.mind.name} — {character.mind.personality}"
    )
    return (
        Message("system", system),
        Message("user", user),
    )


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
            raise RuntimeError(f"Alignment-impulse step requires stage {stage}")

    def check_eligibility(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Alignment impulse requires input")
        state = initial.state
        objective: str | None = None
        if (
            initial.roteiro_enabled
            and initial.alignment_enabled
            and initial.character_id != state.control.controlled_character_id
            and state.direction is not None
        ):
            front = next(
                (
                    f
                    for f in state.front_state.fronts
                    if f.status == "active" and initial.character_id in f.participants
                ),
                None,
            )
            if front is not None:
                beat = next((b for b in front.beats if b.status == "active"), None)
                if beat is not None:
                    objective = beat.objective
        self.container.objective = objective
        self.container.stage = "checked"
        return self

    async def derive(self, *, call: ModelCall) -> Self:
        self._require("checked")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Alignment impulse requires input")
        objective = self.container.objective
        if objective is None or not objective.strip():
            self.container.key = "none"
            self.container.rendered = ""
            self.container.stage = "derived"
            return self

        messages = build_alignment_messages(
            objective,
            initial.state.characters[initial.character_id],
        )
        enum_values: list[JsonValue] = [*IMPULSE_KEYS]
        schema_raw: JsonValue = {
            "type": "object",
            "properties": {"impulse": {"type": "string", "enum": enum_values}},
            "required": ["impulse"],
            "additionalProperties": False,
        }
        schema = JsonSchema(SchemaName(SCHEMA_NAME), decode_schema(schema_raw))
        call_output = await call(
            ModelInput(
                Fresh(messages, schema, TokenCount(64)),
                Observation(
                    initial.state.session_id,
                    initial.turn_number,
                    AGENT,
                    "",
                    None,
                ),
                2,
            )
        )
        admitted = call_output.exchange.admitted
        raw_key = "none"
        if isinstance(admitted, (ObjectOutput, ValueOutput)) and isinstance(admitted.value, dict):
            impulse_val = admitted.value.get("impulse")
            if isinstance(impulse_val, str):
                raw_key = impulse_val.strip()
        key: ImpulseKey = _IMPULSE_BY_KEY.get(raw_key, "none")
        self.container.key = key
        self.container.rendered = render_impulse(key)
        self.container.stage = "derived"
        return self

    def materialize(self) -> Output:
        self._require("derived")
        return Output(key=self.container.key, rendered=self.container.rendered)
