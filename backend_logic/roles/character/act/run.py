from .contracts import CharacterOutput, Input, ModelCall, WhisperGuardSink
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    call: ModelCall,
    on_whisper_guard: WhisperGuardSink | None = None,
) -> CharacterOutput:
    """Source `src/agents/character.py` `act` (lines 637..797)."""
    pipe = Pipe.get(initial).build_messages()
    await pipe.invoke(call=call, on_whisper_guard=on_whisper_guard)
    return pipe.materialize()
