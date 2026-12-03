import re
from typing import Literal, Self

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.roles.director.references.capture.contracts import Input as ReferencesInput
from backend_logic.roles.director.references.capture.run import run as capture_references
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.history import HistoryRecord, InputHistory
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.characters.identity.text.contracts import Input as TextInput
from backend_logic.world.characters.identity.text.run import run as project_text
from backend_logic.world.characters.perspective import PersonView, Perspective
from backend_logic.world.perception.clusters.contracts import Input as ClustersInput
from backend_logic.world.perception.clusters.run import run as clusters_run

from .container import Container, Stage
from .contracts import (
    FALLBACK_REFERENCE,
    MEMORY_KEEP_RAW_TAIL,
    MEMORY_REVISION_TRIGGER,
    Input,
    Output,
)

MAX_RECENT_MEMORY = 24

_INIT_SYSTEM = """\
You maintain the private perspective ledger of ONE roleplay character (the VIEWER).
Compile what the VIEWER currently knows about each OTHER person's identity, based
ONLY on the viewer's own personality and knowledge sheet.

Rules:
- The roster's canonical NAME is machine metadata used as the exact actor_ref.
  The viewer does NOT know it unless their own sheet shows they know that person.
- If the sheet gives no evidence the viewer knows someone, "known_name" is null and
  "reference" is a short viewer-relative description of that person as the viewer
  would perceive them right now (use the scene language).
- Use current appearance only when the roster supplies it. Otherwise use the
  viewer's prior sheet knowledge or a neutral reference, never invent a visible body.
- If the sheet shows a relationship (friend, ex, colleague), "known_name" is the
  name the viewer would use for that person.
- Missing evidence means unknown. Never invent acquaintance. The default is
  "known_name": null; a non-null name is allowed ONLY when a sheet line
  explicitly shows the viewer knows that specific person.
"""

_UPDATE_SYSTEM = """\
You maintain the private perspective ledger of ONE roleplay character (the VIEWER).
Given NEW events the viewer just perceived, decide whether the viewer learned the
name of anyone they did not know yet.

Rules:
- Only the listed UNKNOWN people may change. A name is learned ONLY from events the
  viewer perceived: a self-introduction they heard, someone else addressing that
  person by name in their presence.
- If someone stated a name, the viewer believes THAT stated name even when it
  differs from the canonical machine metadata. Report the viewer's belief.
- If no name was learned, return the person with "known_name": null and an
  optionally refreshed short viewer-relative "reference" (scene language).
- The roster's canonical NAME is machine metadata used as the exact actor_ref only.
"""


def _record_visible_to(record: HistoryRecord, viewer_id: ActorId) -> bool:
    if record.audience is None:
        return True
    return viewer_id in record.audience or record.speaker == viewer_id


def _unprocessed_visible_records(
    history: InputHistory, viewer_id: ActorId, perspective: Perspective
) -> list[tuple[int, HistoryRecord]]:
    return [
        (item.turn_number, record)
        for item in history.inputs
        if item.turn_number > perspective.processed_through_turn
        for record in item.records
        if record.content_type in ("speech", "action")
        and record.speaker != viewer_id
        and _record_visible_to(record, viewer_id)
    ]


def needs_identity_update(
    history: InputHistory, viewer_id: ActorId, perspective: Perspective
) -> bool:
    """Deterministic trigger: strangers remain AND new visible speech/action exists."""
    if not any(view.known_name is None for view in perspective.people.values()):
        return False
    return bool(_unprocessed_visible_records(history, viewer_id, perspective))


def needs_memory_revision(perspective: Perspective) -> bool:
    """Deterministic trigger: enough raw digest lines to be worth condensing."""
    return len(perspective.recent_memory) >= MEMORY_REVISION_TRIGGER


def _viewer_speaker_label(
    speaker: ActorId | Literal["Narrator"],
    canonical_names: dict[ActorId, str],
    perspective: Perspective | None,
) -> str:
    if speaker == "Narrator" or speaker not in canonical_names:
        return speaker
    canonical = canonical_names[speaker]
    if perspective is None:
        return canonical
    view = perspective.people.get(speaker)
    if view is None:
        return canonical
    return view.known_name or view.reference


def capture_memory(
    perspective: Perspective,
    history: InputHistory,
    viewer_id: ActorId,
    characters: dict[ActorId, Character],
) -> None:
    """Fold newly-perceived turns into the viewer's durable memory.

    Deterministic and continuous: appends one viewer-projected digest per
    speech/action the viewer witnessed (their own included) since
    ``memory_through_turn``, without an LLM call.
    """
    new_records = [
        (item.turn_number, record)
        for item in history.inputs
        if item.turn_number > perspective.memory_through_turn
        for record in item.records
        if record.content_type in ("speech", "action")
        and (record.speaker == viewer_id or _record_visible_to(record, viewer_id))
    ]
    if not new_records:
        return
    canonical_names = {cid: char.mind.name for cid, char in characters.items()}
    complete_people: dict[ActorId, PersonView] = {
        cid: perspective.people.get(cid) or PersonView(None, FALLBACK_REFERENCE, 0)
        for cid in canonical_names
        if cid != viewer_id
    }
    for turn_number, record in new_records:
        label = _viewer_speaker_label(record.speaker, canonical_names, perspective)
        content = project_text(
            TextInput(record.content, canonical_names, complete_people, viewer_id, "prose")
        )
        verb = "disse" if record.content_type == "speech" else "fez"
        perspective.recent_memory.append(f"T{turn_number} {label} {verb}: {content}")
    perspective.memory_through_turn = max(
        perspective.memory_through_turn, *(turn for turn, _ in new_records)
    )
    if len(perspective.recent_memory) > MAX_RECENT_MEMORY:
        del perspective.recent_memory[:-MAX_RECENT_MEMORY]


def _build_perspective_schema(subject_references: list[str]) -> JsonSchema:
    raw: JsonValue = {
        "type": "object",
        "properties": {
            "people": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "actor_ref": {"type": "string", "enum": list(subject_references)},
                        "known_name": {"type": ["string", "null"]},
                        "reference": {"type": "string"},
                    },
                    "required": ["actor_ref", "known_name", "reference"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["people"],
        "additionalProperties": False,
    }
    return JsonSchema(SchemaName("perspective_identity"), decode_schema(raw))


def _build_memory_revision_schema() -> JsonSchema:
    raw: JsonValue = {
        "type": "object",
        "properties": {"memory_summary": {"type": "string"}},
        "required": ["memory_summary"],
        "additionalProperties": False,
    }
    return JsonSchema(SchemaName("memory_revision"), decode_schema(raw))


def _build_memory_revision_messages(
    viewer_name: str,
    memory_summary: str,
    older_lines: list[str],
) -> tuple[Message, Message]:
    system = (
        f"You maintain the private memory of the character {viewer_name}.\n"
        "Merge the CURRENT MEMORY SUMMARY and the OLDER MEMORY LINES into ONE\n"
        "updated summary, in the language of the lines.\n"
        "Rules:\n"
        "- Write in FIRST PERSON (this is your own remembered experience, not a\n"
        "  report): no turn markers, no timestamps, flowing sentences.\n"
        "- Preserve exactly: promises and commitments, relationship changes,\n"
        "  secrets/codes/numbers verbatim, unresolved threads, and who did what\n"
        "  to whom. Drop atmosphere and incidental detail.\n"
        "- Only merge what is given: never invent events, names, or feelings.\n"
        "- Refer to each person EXACTLY as the lines refer to them; never merge\n"
        "  two different references into one person, even if they could match.\n"
        "- At most 120 words.\n"
    )
    user = (
        "CURRENT MEMORY SUMMARY:\n"
        f"{memory_summary.strip() or '(none yet)'}\n\n"
        "OLDER MEMORY LINES (oldest to newest, being condensed away):\n"
        + "\n".join(f"  {line}" for line in older_lines)
    )
    return (Message("system", system), Message("user", user))


def _admitted_dict(admitted: object) -> dict[str, JsonValue]:
    if isinstance(admitted, (ObjectOutput, ValueOutput)) and isinstance(admitted.value, dict):
        return dict(admitted.value)
    return {}


def _canonical_people(
    raw: dict[str, JsonValue], public_to_id: dict[str, ActorId]
) -> list[dict[str, JsonValue]]:
    items = raw.get("people")
    if not isinstance(items, list):
        return []
    out: list[dict[str, JsonValue]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        actor_ref = item.get("actor_ref")
        if not isinstance(actor_ref, str) or actor_ref not in public_to_id:
            continue
        out.append(
            {
                "subject_id": public_to_id[actor_ref],
                "known_name": item.get("known_name"),
                "reference": item.get("reference"),
            }
        )
    return out


def _canonical_name_in_evidence(canonical: str, evidence_text: str) -> bool:
    first_name = canonical.split(maxsplit=1)[0]
    return bool(
        re.search(
            rf"\b(?:{re.escape(canonical)}|{re.escape(first_name)})\b",
            evidence_text,
            flags=re.IGNORECASE,
        )
    )


def _validated_people(
    items: list[dict[str, JsonValue]],
    allowed_ids: set[ActorId],
    turn_number: int,
    *,
    previous: dict[ActorId, PersonView] | None = None,
    evidence_text: str = "",
    canonical_names: dict[ActorId, str] | None = None,
) -> dict[ActorId, PersonView]:
    evidence = evidence_text.casefold()
    people: dict[ActorId, PersonView] = {}
    for item in items:
        subject_id = item.get("subject_id")
        if not isinstance(subject_id, str) or subject_id not in allowed_ids or subject_id in people:
            continue
        actor_id = next(cid for cid in allowed_ids if cid == subject_id)
        raw_known = item.get("known_name")
        known_name: str | None = (
            str(raw_known).strip()[:80] or None if raw_known is not None else None
        )
        if known_name is not None and known_name.casefold() not in evidence:
            known_name = None
        canonical = canonical_names.get(actor_id, "") if canonical_names else ""
        if (
            known_name is None
            and canonical
            and _canonical_name_in_evidence(canonical, evidence_text)
        ):
            known_name = canonical
        raw_ref = item.get("reference")
        reference = str(raw_ref if raw_ref is not None else "").strip()[:200]
        if not reference:
            reference = FALLBACK_REFERENCE
        if (
            known_name is None
            and canonical
            and re.search(rf"\b{re.escape(canonical)}\b", reference, flags=re.IGNORECASE)
        ):
            reference = FALLBACK_REFERENCE
        source = turn_number
        if previous is not None and actor_id in previous:
            before = previous[actor_id]
            if before.known_name == known_name and before.reference == reference:
                source = before.source_turn
        people[actor_id] = PersonView(
            known_name=known_name, reference=reference, source_turn=source
        )
    return people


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
            raise RuntimeError(f"Perspective-ensure step requires stage {stage}")

    async def ensure_initialized(self, *, call: ModelCall) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Perspective ensure requires input")
        state = initial.state
        viewer_id = initial.viewer_id
        turn_number = initial.turn_number

        existing = state.character_perspectives.get(viewer_id)
        if existing is not None:
            self.container.perspective = existing
            self.container.initialized = False
            self.container.stage = "initialized"
            return self

        viewer = state.characters[viewer_id]
        subject_ids = [cid for cid in state.characters if cid != viewer_id]
        if not subject_ids:
            perspective = Perspective(
                initialized_turn=turn_number,
                processed_through_turn=turn_number,
                people={},
                recent_memory=[],
                memory_summary="",
                memory_through_turn=0,
            )
            state.character_perspectives[viewer_id] = perspective
            self.container.perspective = perspective
            self.container.initialized = True
            self.container.stage = "initialized"
            return self

        visible_body = clusters_run(
            ClustersInput(state.scene, state.characters, frozenset({viewer_id}))
        ).visible_body_cast
        references = capture_references(ReferencesInput(state.characters, state.scene))
        public_to_id = {references.public(cid): cid for cid in subject_ids}
        roster = [
            f'  canonical name "{state.characters[cid].mind.name}"'
            + (
                f" | visible appearance: {state.characters[cid].body.physical_description[:160]}"
                if cid in visible_body
                else ""
            )
            for cid in subject_ids
        ]
        user = (
            f"VIEWER: {viewer.mind.name}\n"
            f"VIEWER PERSONALITY:\n{viewer.mind.personality}\n"
            "VIEWER KNOWLEDGE:\n"
            + "\n".join(f"  - {fact}" for fact in viewer.mind.knowledge)
            + "\n\nROSTER (canonical machine metadata):\n"
            + "\n".join(roster)
            + "\n\nReport the viewer's current identity knowledge for every roster person."
        )
        messages = (Message("system", _INIT_SYSTEM), Message("user", user))
        schema = _build_perspective_schema(list(public_to_id))
        call_output = await call(
            ModelInput(
                Fresh(
                    messages,
                    schema,
                    # Ref perspective.py:249/350 floors the identity budget at 4096.
                    TokenCount(max(4096, initial.character_max_tokens)),
                ),
                Observation(
                    state.session_id,
                    turn_number,
                    f"perspective:init:{viewer_id}",
                    "",
                    None,
                ),
                2,
            )
        )
        raw = _admitted_dict(call_output.exchange.admitted)
        sheet_text = viewer.mind.personality + "\n" + "\n".join(viewer.mind.knowledge)
        people = _validated_people(
            _canonical_people(raw, public_to_id),
            set(subject_ids),
            turn_number,
            evidence_text=sheet_text,
            canonical_names={cid: state.characters[cid].mind.name for cid in subject_ids},
        )
        for subject_id in subject_ids:
            if subject_id not in people:
                people[subject_id] = PersonView(
                    known_name=None, reference=FALLBACK_REFERENCE, source_turn=turn_number
                )
        perspective = Perspective(
            initialized_turn=turn_number,
            processed_through_turn=turn_number,
            people=people,
            recent_memory=[],
            memory_summary="",
            memory_through_turn=0,
        )
        state.character_perspectives[viewer_id] = perspective
        self.container.perspective = perspective
        self.container.initialized = True
        self.container.stage = "initialized"
        return self

    async def maybe_update_identity(self, *, call: ModelCall) -> Self:
        self._require("initialized")
        initial = self.container.input
        perspective = self.container.perspective
        if initial is None or perspective is None:
            raise RuntimeError("Perspective identity update requires initialized perspective")
        state = initial.state
        viewer_id = initial.viewer_id
        turn_number = initial.turn_number

        if not needs_identity_update(state.history, viewer_id, perspective):
            self.container.identity_updated = False
            self.container.stage = "updated"
            return self

        new_records = _unprocessed_visible_records(state.history, viewer_id, perspective)
        unknown = {
            cid: view
            for cid, view in perspective.people.items()
            if cid in state.characters and view.known_name is None
        }
        perspective.processed_through_turn = max(
            [perspective.processed_through_turn, *(turn for turn, _ in new_records)]
        )
        if not unknown or not new_records:
            self.container.identity_updated = False
            self.container.stage = "updated"
            return self

        references = capture_references(ReferencesInput(state.characters, state.scene))
        public_to_id = {references.public(cid): cid for cid in unknown}
        canonical_names = {cid: char.mind.name for cid, char in state.characters.items()}
        event_lines = [
            f"  Turn {rec_turn} | {record.content_type.upper()} | "
            f"{_viewer_speaker_label(record.speaker, canonical_names, perspective)}: "
            f"{record.content}"
            for rec_turn, record in new_records
        ]
        roster_lines = [
            f'  canonical name "{state.characters[cid].mind.name}" | currently known to the '
            f"viewer as: {view.reference}"
            for cid, view in unknown.items()
            if cid in state.characters
        ]
        user = (
            f"VIEWER: {references.public(viewer_id)}\n"
            "UNKNOWN PEOPLE (canonical machine metadata):\n"
            + "\n".join(roster_lines)
            + "\n\nNEW EVENTS PERCEIVED BY THE VIEWER (oldest to newest):\n"
            + "\n".join(event_lines)
            + "\n\nReport the viewer's updated identity knowledge for the unknown people only."
        )
        messages = (Message("system", _UPDATE_SYSTEM), Message("user", user))
        schema = _build_perspective_schema(list(public_to_id))
        call_output = await call(
            ModelInput(
                Fresh(
                    messages,
                    schema,
                    # Ref perspective.py:249/350 floors the identity budget at 4096.
                    TokenCount(max(4096, initial.character_max_tokens)),
                ),
                Observation(
                    state.session_id,
                    turn_number,
                    f"perspective:update:{viewer_id}",
                    "",
                    None,
                ),
                2,
            )
        )
        raw = _admitted_dict(call_output.exchange.admitted)
        events_text = "\n".join(record.content for _, record in new_records)
        for subject_id, view in _validated_people(
            _canonical_people(raw, public_to_id),
            set(unknown),
            turn_number,
            previous=perspective.people,
            evidence_text=events_text,
            canonical_names={cid: state.characters[cid].mind.name for cid in unknown},
        ).items():
            perspective.people[subject_id] = view
        self.container.identity_updated = True
        self.container.stage = "updated"
        return self

    def capture_memory(self) -> Self:
        self._require("updated")
        initial = self.container.input
        perspective = self.container.perspective
        if initial is None or perspective is None:
            raise RuntimeError("Perspective memory capture requires updated perspective")
        capture_memory(
            perspective,
            initial.state.history,
            initial.viewer_id,
            initial.state.characters,
        )
        self.container.stage = "captured"
        return self

    async def maybe_revise_memory(self, *, call: ModelCall) -> Self:
        self._require("captured")
        initial = self.container.input
        perspective = self.container.perspective
        if initial is None or perspective is None:
            raise RuntimeError("Perspective memory revision requires captured memory")
        state = initial.state
        viewer_id = initial.viewer_id
        turn_number = initial.turn_number

        if not needs_memory_revision(perspective):
            self.container.memory_revised = False
            self.container.stage = "revised"
            return self

        older = perspective.recent_memory[:-MEMORY_KEEP_RAW_TAIL]
        if not older or viewer_id not in state.characters:
            self.container.memory_revised = False
            self.container.stage = "revised"
            return self

        viewer_name = state.characters[viewer_id].mind.name
        messages = _build_memory_revision_messages(viewer_name, perspective.memory_summary, older)
        schema = _build_memory_revision_schema()
        try:
            call_output = await call(
                ModelInput(
                    Fresh(messages, schema, initial.summarizer_max_tokens),
                    Observation(
                        state.session_id,
                        turn_number,
                        f"perspective:memory:{viewer_id}",
                        "",
                        None,
                    ),
                    2,
                )
            )
            raw = _admitted_dict(call_output.exchange.admitted)
            raw_summary = raw.get("memory_summary")
            revised = str(raw_summary).strip() if raw_summary is not None else ""
        except Exception:  # noqa: BLE001 - maintenance must never fail the turn
            self.container.memory_revised = False
            self.container.stage = "revised"
            return self

        if not revised:
            self.container.memory_revised = False
            self.container.stage = "revised"
            return self

        perspective.memory_summary = revised
        del perspective.recent_memory[:-MEMORY_KEEP_RAW_TAIL]
        self.container.memory_revised = True
        self.container.stage = "revised"
        return self

    def materialize(self) -> Output:
        self._require("revised")
        if self.container.perspective is None:
            raise RuntimeError("Perspective ensure has not completed")
        return Output(
            perspective=self.container.perspective,
            initialized=self.container.initialized,
            identity_updated=self.container.identity_updated,
            memory_revised=self.container.memory_revised,
        )
