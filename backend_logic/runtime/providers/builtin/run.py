from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama

from ..contracts import Provider


def run() -> tuple[Provider, ...]:
    """Fresh instances per call, in Source registration order (llama.cpp, then DeepSeek).

    The application composition registers each entry through `providers.register`, so a
    later entry with the same name replaces an earlier one in place. This is the seam
    an extension wraps to add or replace a provider; the core keeps no other list.
    """
    return (Llama(), DeepSeek())
