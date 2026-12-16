from dataclasses import replace
from typing import Self

from backend_logic.conversation.confidentiality.contracts import Redact
from backend_logic.conversation.confidentiality.run import run as redact_confidential
from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.roles.character.act.contracts import (
    CHARACTER_RESPONSE_SCHEMA,
    CharacterOutput,
    ModelCall,
    PromptInput,
)
from backend_logic.roles.character.act.pipeline import (
    build_character_messages,
    echoed_output_field,
    leaked_secret_tokens,
    normalize_output,
    promote_physical_sentences,
)
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.characters.identity.text.contracts import Input as TextInput
from backend_logic.world.characters.identity.text.run import run as project_text
from backend_logic.world.characters.perspective import PersonView, Perspective
from backend_logic.world.scene.contracts import Scene

from .container import Container, Stage
from .contracts import (
    AGENT,
    ALTERNATIVES_INSTRUCTION,
    SCHEMA_NAME,
    Input,
    SuggestedMove,
)

_SUGGESTION_SCHEMA: JsonValue = {
    "type": "object",
    "properties": {
        "suggestions": {
            "type": "array",
            "items": CHARACTER_RESPONSE_SCHEMA,
            "minItems": 3,
            "maxItems": 3,
        }
    },
    "required": ["suggestions"],
    "additionalProperties": False,
}


def build_suggestion_context(
    scene: Scene,
    characters: dict[ActorId, Character],
    target_id: ActorId,
    narrator_directives: str = "",
    viewer_perspective: Perspective | None = None,
) -> str:
    """Keep shared setting and rules; physical knowledge stays in witnessed memory."""
    context = f"Current setting: {scene.location} | {scene.time_of_day}"
    if narrator_directives.strip():
        context += "\nWORLD RULES (tone and setting):\n" + narrator_directives.strip()
    canonical_names = {cid: char.mind.name for cid, char in characters.items()}
    if viewer_perspective is None:
        # Ref project_text_for_viewer(perspective=None): only actor IDs are replaced.
        return project_text(TextInput(context, canonical_names, {}, target_id, "unledgered"))
    raw_people = viewer_perspective.people
    people: dict[ActorId, PersonView] = {
        cid: (
            PersonView(
                raw_people[cid].known_name, raw_people[cid].reference, raw_people[cid].source_turn
            )
            if cid in raw_people
            else PersonView(None, "an unfamiliar person", 0)
        )
        for cid in canonical_names
        if cid != target_id
    }
    return project_text(TextInput(context, canonical_names, people, target_id, "prose"))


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
            raise RuntimeError(f"Suggest-moves step requires stage {stage}")

    def build_messages(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Suggest moves requires input")
        context = build_suggestion_context(
            initial.scene,
            initial.characters,
            initial.target_id,
            initial.narrator_directives,
            initial.viewer_perspective,
        )
        messages = build_character_messages(
            PromptInput(
                character=initial.characters[initial.target_id],
                character_id=initial.target_id,
                context=context,
                history=initial.history,
                characters=initial.characters,
                scene=initial.scene,
                output_tokens=initial.output_tokens,
                context_max=initial.context_max,
                max_sentences=initial.max_sentences,
                viewer_perspective=initial.viewer_perspective,
                dispositions=initial.dispositions,
            )
        )
        last = messages[-1]
        self.container.messages = (
            *messages[:-1],
            Message(last.role, last.content + "\n\n" + ALTERNATIVES_INSTRUCTION),
        )
        self.container.stage = "built"
        return self

    async def invoke(self, *, call: ModelCall) -> Self:
        self._require("built")
        initial = self.container.input
        messages = self.container.messages
        if initial is None or not messages:
            raise RuntimeError("Suggest moves requires built messages")
        schema = JsonSchema(SchemaName(SCHEMA_NAME), decode_schema(_SUGGESTION_SCHEMA))
        max_tokens = TokenCount(3 * initial.output_tokens)
        correction = ""
        for attempt in range(2):
            if correction:
                last = messages[-1]
                request_messages = (*messages[:-1], Message(last.role, last.content + correction))
            else:
                request_messages = messages
            request = ModelInput(
                Fresh(request_messages, schema, max_tokens),
                Observation(
                    initial.session_id,
                    initial.turn_number,
                    AGENT,
                    "suggestion_output" if correction else "",
                    None,
                ),
                2,
            )
            call_output = await call(request)
            admitted = call_output.exchange.admitted
            if not isinstance(admitted, (ObjectOutput, ValueOutput)) or not isinstance(
                admitted.value, dict
            ):
                raise ValueError("Invalid Character suggestions response")
            raw_suggestions = admitted.value.get("suggestions")
            if not isinstance(raw_suggestions, list):
                raise ValueError("Invalid Character suggestions response")
            outputs: list[CharacterOutput] = []
            issues: list[str] = []
            for raw_item in raw_suggestions:
                if not isinstance(raw_item, dict):
                    raise ValueError("Invalid Character suggestion item")
                try:
                    output = normalize_output(raw_item)
                except ValueError:
                    if attempt == 0:
                        issues.append(
                            "Keep movement only in action_intent; fill at least one field."
                        )
                        continue
                    output = normalize_output(promote_physical_sentences(raw_item))
                leaked = leaked_secret_tokens(
                    output.speech,
                    initial.history,
                    initial.characters,
                    initial.target_id,
                    initial.scene,
                    None,
                )
                echoed = echoed_output_field(output, initial.history, initial.target_id)
                if attempt == 0 and (leaked or echoed):
                    issues.append(
                        "Do not expose whispered secrets in speech or repeat recent sentences."
                    )
                elif leaked:
                    redacted = redact_confidential(Redact(output.speech or "", leaked)).text
                    output = replace(output, speech=redacted)
                if attempt == 1 and echoed:
                    other = output.speech if echoed == "thought" else output.thought
                    if other:
                        output = (
                            replace(output, thought=None)
                            if echoed == "thought"
                            else replace(output, speech=None)
                        )
                outputs.append(output)
            if issues:
                unique_issues: list[str] = []
                for issue in issues:
                    if issue not in unique_issues:
                        unique_issues.append(issue)
                correction = "\nCORRECTION:\n" + "\n".join(unique_issues)
                continue
            self.container.suggestions = [
                SuggestedMove(item.speech or "", item.thought or "", item.action_intent or "")
                for item in outputs
            ]
            self.container.stage = "suggested"
            return self
        raise ValueError("Invalid Character suggestions after correction")

    def materialize(self) -> list[SuggestedMove]:
        self._require("suggested")
        return list(self.container.suggestions)
