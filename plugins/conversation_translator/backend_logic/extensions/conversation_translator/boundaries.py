"""What each wrapper translates, and how the translation goes back into the same value.

Selection takes exactly the conversation texts the Source output projection exposed
(turn narration, responses and effective input; history `content`; suggestions; opening
suggestions); names, labels, routing ids, audiences and every other field are copied
unchanged. Rendering rebuilds the same structure with only those texts replaced, so a
wrapper can never add, drop or reorder anything, nor turn a blank text into a non-blank one.
"""

from dataclasses import replace

from backend_logic.sessions.presentation.contracts import (
    MoveSuggestion,
    OpeningSuggestionsPayload,
    SuggestionsPayload,
)
from backend_logic.sessions.reader.contracts import ReaderHistory, ReaderState
from backend_logic.sessions.turn.execute.contracts import (
    EffectiveInputView,
    ReaderCharacterResponse,
    TurnBeat,
    TurnResult,
)
from backend_logic.sessions.turn.input.contracts import InputTexts

from .contracts import Batch
from .translate import run as translating


async def translate_input(initial: InputTexts) -> InputTexts:
    """Portuguese submission to English: speech, thought, action and the manual event."""
    texts = await translating.run(
        Batch(
            {
                "speech": initial.speech,
                "thought": initial.thought,
                "action": initial.action,
                "event": initial.event,
            },
            "Portuguese",
            "English",
            "turn-input",
        )
    )
    return InputTexts(texts["speech"], texts["thought"], texts["action"], texts["event"])


def _select_responses(
    texts: dict[str, str], prefix: str, responses: list[ReaderCharacterResponse]
) -> None:
    for index, response in enumerate(responses):
        for name, value in (
            ("speech", response.speech),
            ("thought", response.thought),
            ("action_intent", response.action_intent),
        ):
            if value is not None:
                texts[f"{prefix}/{index}/{name}"] = value


def _render_responses(
    texts: dict[str, str], prefix: str, responses: list[ReaderCharacterResponse]
) -> list[ReaderCharacterResponse]:
    def text(index: int, name: str, value: str | None) -> str | None:
        return None if value is None else texts[f"{prefix}/{index}/{name}"]

    return [
        replace(
            response,
            speech=text(index, "speech", response.speech),
            thought=text(index, "thought", response.thought),
            action_intent=text(index, "action_intent", response.action_intent),
        )
        for index, response in enumerate(responses)
    ]


async def translate_turn(initial: TurnResult) -> TurnResult:
    """The projected turn, English to Portuguese: every beat, the repeated last beat at the
    top level, and the effective input. Equal texts share one cache entry."""
    texts: dict[str, str] = {"narration": initial.narration}
    _select_responses(texts, "responses", initial.character_responses)
    for index, beat in enumerate(initial.beats):
        texts[f"beats/{index}/narration"] = beat.narration
        _select_responses(texts, f"beats/{index}/responses", beat.character_responses)
    if initial.effective_input is not None:
        texts["effective_input/speech"] = initial.effective_input.speech
        texts["effective_input/thought"] = initial.effective_input.thought
        texts["effective_input/action"] = initial.effective_input.action

    translated = await translating.run(Batch(texts, "English", "Portuguese", "turn"))

    beats: list[TurnBeat] = [
        replace(
            beat,
            narration=translated[f"beats/{index}/narration"],
            character_responses=_render_responses(
                translated, f"beats/{index}/responses", beat.character_responses
            ),
        )
        for index, beat in enumerate(initial.beats)
    ]
    effective_input = (
        None
        if initial.effective_input is None
        else EffectiveInputView(
            translated["effective_input/speech"],
            translated["effective_input/thought"],
            translated["effective_input/action"],
        )
    )
    return replace(
        initial,
        narration=translated["narration"],
        character_responses=_render_responses(translated, "responses", initial.character_responses),
        beats=beats,
        effective_input=effective_input,
    )


async def _translate_rows(rows: list[ReaderHistory], batch: Batch) -> list[ReaderHistory]:
    translated = await translating.run(batch)
    return [replace(row, content=translated[str(index)]) for index, row in enumerate(rows)]


async def translate_history(initial: list[ReaderHistory]) -> list[ReaderHistory]:
    texts = {str(index): row.content for index, row in enumerate(initial)}
    return await _translate_rows(initial, Batch(texts, "English", "Portuguese", "history"))


async def translate_state(initial: ReaderState) -> ReaderState:
    """Only the history contents, as the Source state projection selected them."""
    texts = {str(index): row.content for index, row in enumerate(initial.history)}
    rows = await _translate_rows(initial.history, Batch(texts, "English", "Portuguese", "state"))
    return replace(initial, history=rows)


async def translate_suggestions(initial: SuggestionsPayload) -> SuggestionsPayload:
    texts: dict[str, str] = {}
    for index, entry in enumerate(initial.suggestions):
        texts[f"{index}/speech"] = entry.speech
        texts[f"{index}/thought"] = entry.thought
        texts[f"{index}/action"] = entry.action
    translated = await translating.run(Batch(texts, "English", "Portuguese", "suggestions"))
    return SuggestionsPayload(
        [
            MoveSuggestion(
                translated[f"{index}/speech"],
                translated[f"{index}/thought"],
                translated[f"{index}/action"],
            )
            for index in range(len(initial.suggestions))
        ]
    )


async def translate_opening_suggestions(
    initial: OpeningSuggestionsPayload,
) -> OpeningSuggestionsPayload:
    texts = {str(index): text for index, text in enumerate(initial.suggestions)}
    translated = await translating.run(Batch(texts, "English", "Portuguese", "opening-suggestions"))
    return OpeningSuggestionsPayload(
        [translated[str(index)] for index in range(len(initial.suggestions))]
    )
