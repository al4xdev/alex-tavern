from collections.abc import Sequence
from typing import Literal, Self

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.disposition import Disposition, Dispositions

from .container import Container, Stage
from .contracts import (
    AGENT,
    DEFAULT_BASELINE,
    DEFAULT_GRAVITY,
    SCHEMA_NAME,
    Axis,
    Direction,
    Input,
    Intensity,
    Output,
    RelationshipDelta,
)

DYADIC_AXES: tuple[Axis, ...] = ("trust", "warmth")
_APPRAISED_TYPES = frozenset({"speech", "action", "narration"})

_APPRAISAL_SCHEMA: JsonValue = {
    "type": "object",
    "properties": {
        "shifts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "observer": {"type": "string"},
                    "target": {"type": "string"},
                    "axis": {"type": "string", "enum": ["trust", "warmth"]},
                    "direction": {"type": "string", "enum": ["up", "down"]},
                    "intensity": {"type": "string", "enum": ["slight", "strong"]},
                    "evidence": {"type": "string"},
                },
                "required": [
                    "observer",
                    "target",
                    "axis",
                    "direction",
                    "intensity",
                    "evidence",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["shifts"],
    "additionalProperties": False,
}


def clamp(x: float) -> float:
    """Confine a scalar to the unit interval."""
    if x < 0.0:
        return 0.0
    if x > 1.0:
        return 1.0
    return x


def _grav(gravity: float | None) -> float:
    return DEFAULT_GRAVITY if gravity is None else clamp(gravity)


def ensure_dyad(
    dispositions: Dispositions,
    observer: ActorId,
    target: ActorId,
    *,
    baselines: dict[str, float] | None = None,
    gravity: float | None = None,
) -> dict[str, Disposition]:
    """Lazily materialize the dyadic axes observer->target (idempotent)."""
    baselines = baselines or {}
    axes = dispositions.per_dyad.setdefault(observer, {}).setdefault(target, {})
    for axis in DYADIC_AXES:
        if axis in axes:
            continue
        base = clamp(float(baselines.get(axis, DEFAULT_BASELINE)))
        axes[axis] = Disposition(baseline=base, value=base, gravity=_grav(gravity))
    return axes


def nudge(disp: Disposition, amount: float) -> None:
    """Integrate a signed delta into a scalar, clamped."""
    disp.value = clamp(disp.value + amount)


def _relax(disp: Disposition) -> None:
    disp.value = clamp(disp.value + disp.gravity * (disp.baseline - disp.value))


def apply_gravity(dispositions: Dispositions) -> None:
    """One relaxation step: every live axis eases toward its baseline set-point."""
    for targets in dispositions.per_dyad.values():
        for axes in targets.values():
            for disp in axes.values():
                _relax(disp)


def _parse_axis(raw: object) -> Axis | None:
    if raw == "trust":
        return "trust"
    if raw == "warmth":
        return "warmth"
    return None


def _parse_direction(raw: object) -> Direction | None:
    if raw == "up":
        return "up"
    if raw == "down":
        return "down"
    return None


def _parse_intensity(raw: object) -> Intensity | None:
    if raw == "slight":
        return "slight"
    if raw == "strong":
        return "strong"
    return None


def parse_relationship_deltas(raw: object, present: set[ActorId]) -> list[RelationshipDelta]:
    """Turn the auditor's JSON into validated deltas scoped to present characters."""
    if not isinstance(raw, list):
        return []
    deltas: list[RelationshipDelta] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        observer = ActorId(str(item.get("observer", "")))
        target = ActorId(str(item.get("target", "")))
        axis = _parse_axis(item.get("axis"))
        direction = _parse_direction(item.get("direction"))
        intensity = _parse_intensity(item.get("intensity"))
        if (
            observer == target
            or observer not in present
            or target not in present
            or axis is None
            or direction is None
            or intensity is None
        ):
            continue
        deltas.append(
            RelationshipDelta(
                observer=observer,
                target=target,
                axis=axis,
                direction=direction,
                intensity=intensity,
                evidence=str(item.get("evidence", "")).strip(),
            )
        )
    return deltas


def _record_visible_to(record: HistoryRecord, observer: ActorId) -> bool:
    if record.audience is None:
        return True
    return observer in record.audience or record.speaker == observer


def witnessed_relationship_deltas(
    state: SessionState,
    deltas: Sequence[RelationshipDelta],
    turn_number: int,
) -> list[RelationshipDelta]:
    """Keep only posterior revisions grounded in evidence the observer perceived."""
    records = [
        record
        for item in state.history.inputs
        if item.turn_number == turn_number
        for record in item.records
        if record.content_type in ("speech", "action")
    ]
    kept: list[RelationshipDelta] = []
    for delta in deltas:
        witnessed = any(
            record.speaker == delta.target and _record_visible_to(record, delta.observer)
            for record in records
        )
        if witnessed:
            kept.append(delta)
    return kept


def integrate_appraisal(
    dispositions: Dispositions,
    deltas: Sequence[RelationshipDelta],
) -> None:
    """Fold directional deltas into the scalar substrate (pure code)."""
    for delta in deltas:
        if delta.observer == delta.target:
            continue
        axes = ensure_dyad(dispositions, delta.observer, delta.target)
        nudge(axes[delta.axis], delta.signed_amount)


def build_appraisal_messages(state: SessionState) -> tuple[Message, Message]:
    """Frame the latest turn for a blind, Director-side relationship appraisal."""
    audited: list[tuple[int, HistoryRecord]] = [
        (item.turn_number, rec)
        for item in state.history.inputs
        for rec in item.records
        if rec.content_type in _APPRAISED_TYPES
    ]

    def label(speaker: ActorId | Literal["Narrator"]) -> str:
        if speaker == "Narrator":
            return "Narrator"
        char = state.characters.get(speaker)
        return char.mind.name if char is not None else str(speaker)

    latest_turn = audited[-1][0] if audited else 0
    context = [rec for turn, rec in audited if turn < latest_turn][-6:]
    under = [rec for turn, rec in audited if turn == latest_turn]
    under_lines = [f"  {label(r.speaker)}: {r.content[:240]}" for r in under] or ["  (no turn yet)"]

    roster = ", ".join(
        f"{cid}={state.characters[cid].mind.name}"
        for cid in state.scene.present_characters
        if cid != "Player" and cid in state.characters
    )
    lines = [
        f"LOCATION: {state.scene.location} | TIME: {state.scene.time_of_day}",
        f"ROSTER (id=name; use the ids in your answer): {roster}",
        "PRIOR CONTEXT (oldest to newest, for grounding only):",
        *(f"  {label(r.speaker)}: {r.content[:160]}" for r in context),
        "",
        "TURN UNDER APPRAISAL (judge only this block):",
        *under_lines,
    ]
    system = (
        "You audit whether anyone's FEELING toward another person shifted on the\n"
        "most recent turn of a roleplay scene. Return, as a json object, a list of\n"
        "directional shifts — one per ordered pair (observer -> target) whose\n"
        "trust or warmth MATERIALLY moved on the TURN UNDER APPRAISAL.\n"
        "Two axes only:\n"
        "- trust: how much the observer relies on / believes the target (moves when\n"
        "  the target keeps or breaks a word, helps, betrays, deceives, protects).\n"
        "- warmth: how warmly the observer feels toward the target (moves when the\n"
        "  target is kind, generous, cruel, insulting, hostile).\n"
        "For each shift give: observer (id), target (id), axis (trust|warmth),\n"
        "direction (up|down), intensity (slight|strong), and evidence (the concrete\n"
        "words that prove it).\n"
        "ATTRIBUTION (get the direction of the pair right):\n"
        "- When one character ACTS toward another, the shift is in the RECIPIENT's\n"
        "  feeling toward the ACTOR. The one betrayed, helped, insulted, or\n"
        "  protected is the OBSERVER whose trust/warmth moves; the actor is the\n"
        "  TARGET. E.g. if B betrays A, it is A->B trust that drops (A no longer\n"
        "  trusts B), not B->A.\n"
        "DISCIPLINE:\n"
        "- Most turns shift nothing: return an empty list. A plain question, a\n"
        "  greeting, moving about, or re-describing the scene shifts NOTHING.\n"
        "- Only a genuine act toward someone counts, and only for who would feel it.\n"
        "- Use ONLY roster ids for observer/target; never invent a pair not present.\n"
    )
    return (
        Message("system", system),
        Message("user", "\n".join(lines)),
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
            raise RuntimeError(f"Disposition-appraise step requires stage {stage}")

    async def appraise(self, *, call: ModelCall) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Disposition appraise requires input")
        if not initial.enabled:
            self.container.ran = False
            self.container.stage = "appraised"
            return self

        messages = build_appraisal_messages(initial.state)
        schema = JsonSchema(
            SchemaName(SCHEMA_NAME),
            decode_schema(_APPRAISAL_SCHEMA),
        )
        call_output = await call(
            ModelInput(
                Fresh(messages, schema, TokenCount(1024)),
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
        raw_value = (
            admitted.value
            if isinstance(admitted, (ObjectOutput, ValueOutput))
            and isinstance(admitted.value, dict)
            else {}
        )
        present = {
            cid
            for cid in initial.state.scene.present_characters
            if cid != "Player" and cid in initial.state.characters
        }
        parsed = parse_relationship_deltas(raw_value.get("shifts"), present)
        witnessed = witnessed_relationship_deltas(initial.state, parsed, initial.turn_number)
        self.container.deltas = tuple(witnessed)
        self.container.ran = True
        self.container.stage = "appraised"
        return self

    def integrate_and_relax(self) -> Self:
        self._require("appraised")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Disposition appraise requires input")
        if self.container.ran:
            integrate_appraisal(initial.state.dispositions, self.container.deltas)
            apply_gravity(initial.state.dispositions)
        self.container.stage = "integrated"
        return self

    def materialize(self) -> Output:
        self._require("integrated")
        return Output(self.container.deltas, self.container.ran)
