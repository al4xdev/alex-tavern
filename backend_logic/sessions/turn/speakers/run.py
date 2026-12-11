from .contracts import (
    AlignmentImpulseLookup,
    Input,
    ModelCall,
    Output,
    PreparePerspective,
    SpeechDropSink,
    WhisperGuardSink,
)
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    call: ModelCall,
    prepare_perspective: PreparePerspective | None = None,
    alignment_impulse: AlignmentImpulseLookup | None = None,
    on_whisper_guard: WhisperGuardSink | None = None,
    on_speech_drop: SpeechDropSink | None = None,
) -> Output:
    """Source `_admissible_speech_intents`, `_run_speaker_queue`, `_resolve_speech_intents`."""
    pipe = Pipe.get(initial).admit_intents(on_speech_drop=on_speech_drop)
    await pipe.run_queue(
        call=call,
        prepare_perspective=prepare_perspective,
        alignment_impulse=alignment_impulse,
        on_whisper_guard=on_whisper_guard,
    )
    await pipe.resolve_intents(
        call=call,
        prepare_perspective=prepare_perspective,
        alignment_impulse=alignment_impulse,
        on_whisper_guard=on_whisper_guard,
        on_speech_drop=on_speech_drop,
    )
    return pipe.materialize()
