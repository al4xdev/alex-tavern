from collections.abc import Callable
from typing import Literal, Self

from backend_logic.presentation.contracts import OutputContext, OutputFilter, OutputTexts
from backend_logic.sessions.reader.contracts import ReaderHistory
from backend_logic.sessions.reader.project.contracts import Input as ProjectionInput
from backend_logic.sessions.reader.project.history import run as history
from backend_logic.sessions.reader.project.history.contracts import Input as HistoryInput
from backend_logic.sessions.reader.project.scope import run as scoping
from backend_logic.sessions.state.history import ContentType
from backend_logic.sessions.turn.execute.contracts import (
    EffectiveInputView,
    ReaderCharacterResponse,
    TurnBeat,
    TurnResult,
)
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.identity.text import run as projecting
from backend_logic.world.characters.identity.text.contracts import Input as TextInput

from .container import Container, ReceiptKey
from .contracts import CanonicalBeat, Input


def _beat_paths(prefix: str, beat: TurnBeat) -> list[tuple[str, str]]:
    """Ref engine_io.OutputProjection.beat: narration, then present response strings."""
    paths = [(f"{prefix}narration", beat.narration)]
    for index, entry in enumerate(beat.character_responses):
        for name, value in (
            ("speech", entry.speech),
            ("thought", entry.thought),
            ("action_intent", entry.action_intent),
        ):
            if value is not None:
                paths.append((f"{prefix}character_responses/{index}/{name}", value))
    return paths


def _filtered_beat(prefix: str, beat: TurnBeat, texts: dict[str, str]) -> TurnBeat:
    def text(key: str, value: str | None) -> str | None:
        return texts.get(f"{prefix}{key}", value) if value is not None else None

    return TurnBeat(
        narration=texts[f"{prefix}narration"],
        character_responses=[
            ReaderCharacterResponse(
                character_id=entry.character_id,
                speaker=entry.speaker,
                speech=text(f"character_responses/{index}/speech", entry.speech),
                thought=text(f"character_responses/{index}/thought", entry.thought),
                action_intent=text(
                    f"character_responses/{index}/action_intent", entry.action_intent
                ),
            )
            for index, entry in enumerate(beat.character_responses)
        ],
        next_speakers=list(beat.next_speakers),
        turn_number=beat.turn_number,
    )


class Pipe:
    """Expose accepted viewer records, never canonical resolution texts."""

    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_scope(self) -> Self:
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Turn presentation requires input")
        state = initial.state
        self.container.scope = scoping.run(
            ProjectionInput(state, state.control.controlled_character_id)
        )
        return self

    def index_receipts(self) -> Self:
        """Receipts are the reader's OWN projected history rows (same visibility policy
        as GET /state: thoughts only for their author, audience membership or authorship).

        Keyed by projected text: projecting a canonical result text with the same scope
        yields the same string, so a canonical claim is licensed only by a visible
        record of the same turn, author and kind.
        """
        initial, scope = self.container.input, self.container.scope
        if initial is None or scope is None:
            raise RuntimeError("Turn presentation receipts require scope")
        receipts: dict[ReceiptKey, ReaderHistory] = {}
        for row in history.run(HistoryInput(initial.state.history, scope)):
            author: ActorId | Literal["Narrator"] = (
                "Narrator" if row.speaker_routing_id is None else row.speaker_routing_id
            )
            receipts.setdefault((row.turn_number, author, row.content_type, row.content), row)
        self.container.receipts = receipts
        return self

    def project(self) -> Self:
        initial, scope, receipts = (
            self.container.input,
            self.container.scope,
            self.container.receipts,
        )
        if initial is None or scope is None or receipts is None:
            raise RuntimeError("Turn presentation projection requires receipts")
        state = initial.state
        viewer = scope.viewer.routing_id

        def reader_text(text: str) -> str:
            return projecting.run(
                TextInput(text, scope.canonical_names, scope.people, viewer, "prose")
            )

        def receipt(
            step: int, author: ActorId | Literal["Narrator"], kind: ContentType, text: str | None
        ) -> ReaderHistory | None:
            if not text:
                return None
            return receipts.get((step, author, kind, reader_text(text)))

        def project(beat: CanonicalBeat) -> TurnBeat:
            step = beat.turn_number
            narration = receipt(step, "Narrator", "narration", beat.narration)
            responses: list[ReaderCharacterResponse] = []
            for entry in beat.responses:
                author = entry.character_id
                if author not in state.characters:
                    continue
                speech = receipt(step, author, "speech", entry.speech)
                thought = receipt(step, author, "thought", entry.thought)
                action = receipt(step, author, "action", entry.action_intent)
                label = next((row.speaker for row in (speech, thought, action) if row), None)
                if label is None:
                    continue
                responses.append(
                    ReaderCharacterResponse(
                        character_id=author,
                        speaker=label,
                        speech=speech.content if speech else None,
                        thought=thought.content if thought else None,
                        action_intent=action.content if action else None,
                    )
                )
            return TurnBeat(
                narration=narration.content if narration else "",
                character_responses=responses,
                next_speakers=[
                    actor
                    for actor in beat.next_speakers
                    if actor == "Narrator" or actor in state.characters
                ],
                turn_number=step,
            )

        beats = [project(beat) for beat in initial.beats]
        # Ref _EMPTY_BEAT: no accepted beat still yields a coherent, honest answer.
        last = beats[-1] if beats else TurnBeat("", [], [], 0)
        effective = initial.effective_input
        self.container.output = TurnResult(
            narration=last.narration,
            character_responses=last.character_responses,
            next_speakers=last.next_speakers,
            turn_number=last.turn_number,
            beats=beats,
            burst_stop_reason=initial.stop_reason,
            # An owned input may be accepted without a resolution beat: it is an
            # attributed submission, projected as text, not an unmatched outcome claim.
            effective_input=(
                None
                if effective is None
                else EffectiveInputView(
                    reader_text(effective.speech),
                    reader_text(effective.thought),
                    reader_text(effective.action),
                )
            ),
            automatic_compaction=initial.automatic_compaction,
            transformed_fields=initial.transformed_fields,
        )
        return self

    async def present(
        self, *, output_filter: OutputFilter, new_operation_id: Callable[[], str]
    ) -> Self:
        """engine.output AFTER the viewer projection, over the source OutputProjection
        paths: the top-level beat, `beats/{i}/...`, then `effective_input/{field}`."""
        initial, projected = self.container.input, self.container.output
        if initial is None or projected is None:
            raise RuntimeError("Turn presentation requires the projection")
        top = TurnBeat(
            projected.narration,
            projected.character_responses,
            projected.next_speakers,
            projected.turn_number,
        )
        pairs = _beat_paths("", top)
        for index, beat in enumerate(projected.beats):
            pairs.extend(_beat_paths(f"beats/{index}/", beat))
        effective = projected.effective_input
        if effective is not None:
            pairs.extend(
                [
                    ("effective_input/speech", effective.speech),
                    ("effective_input/thought", effective.thought),
                    ("effective_input/action", effective.action),
                ]
            )
        texts = dict(pairs)
        state = initial.state
        draft = OutputTexts("turn", state.control.controlled_character_id, texts)
        filtered = await output_filter.filter(
            draft,
            context=OutputContext(state, max(1, projected.turn_number), new_operation_id()),
        )
        draft.validate_transform(filtered)
        out = filtered.texts
        last = _filtered_beat("", top, out)
        self.container.output = TurnResult(
            narration=last.narration,
            character_responses=last.character_responses,
            next_speakers=last.next_speakers,
            turn_number=last.turn_number,
            beats=[
                _filtered_beat(f"beats/{index}/", beat, out)
                for index, beat in enumerate(projected.beats)
            ],
            burst_stop_reason=projected.burst_stop_reason,
            effective_input=(
                None
                if effective is None
                else EffectiveInputView(
                    out["effective_input/speech"],
                    out["effective_input/thought"],
                    out["effective_input/action"],
                )
            ),
            automatic_compaction=projected.automatic_compaction,
            transformed_fields=projected.transformed_fields,
        )
        return self

    def materialize(self) -> TurnResult:
        if self.container.output is None:
            raise RuntimeError("Turn presentation has not completed")
        return self.container.output
