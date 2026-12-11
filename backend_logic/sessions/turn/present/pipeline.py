from collections.abc import Callable
from typing import Literal, Self

from backend_logic.sessions.presentation.present import run as presenting
from backend_logic.sessions.presentation.present.contracts import Input as PresentInput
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
from backend_logic.storage.files import FileStore
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.identity.text import run as projecting
from backend_logic.world.characters.identity.text.contracts import Input as TextInput

from .container import Container, ReceiptKey
from .contracts import CanonicalBeat, Input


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
        self.container.projected = TurnResult(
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

    async def present(self, *, store: FileStore, new_operation_id: Callable[[], str]) -> Self:
        """Retain the projection, then run the presentation seam on it (Source
        `_present_output(game, "turn", result, retain=True)`).

        The turn is already published: a failure here is the output BoundaryError for
        "turn" with `committed=True` and, once retained, the operation id that
        `presentation.retry` serves; nothing is regenerated or replayed.
        """
        initial, projected = self.container.input, self.container.projected
        if initial is None or projected is None:
            raise RuntimeError("Turn presentation requires the projection")
        presented = await presenting.run(
            PresentInput(initial.state, "turn", projected, retain=True),
            store=store,
            new_operation_id=new_operation_id,
        )
        if not isinstance(presented, TurnResult):
            raise RuntimeError("Presentation output did not return TurnResult")
        self.container.output = presented
        return self

    def materialize(self) -> TurnResult:
        if self.container.output is None:
            raise RuntimeError("Turn presentation has not completed")
        return self.container.output
