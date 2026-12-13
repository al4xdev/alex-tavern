from backend_logic.sessions.turn.input.contracts import InputTexts

from .pipeline import Pipe


async def run(initial: InputTexts) -> InputTexts:
    """The submitted texts with speech, thought and action grammar-corrected.

    Runs inside the turn operation (the model call needs its scope). Nothing to correct
    (speech, thought and action all blank) means no model call. Any model, admission or
    emptiness failure propagates: the core turns it into the input BoundaryError before
    commit, and the plugin stays enabled.
    """
    if not (initial.speech.strip() or initial.thought.strip() or initial.action.strip()):
        return initial
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .select()
                .build_request()
    )
    # fmt: on
    await pipe.ask()
    return pipe.admit().materialize()
