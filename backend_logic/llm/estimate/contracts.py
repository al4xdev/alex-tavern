from dataclasses import dataclass, field
from typing import Literal, NewType

CharacterCount = NewType("CharacterCount", int)
EstimatedTokens = NewType("EstimatedTokens", int)


@dataclass(frozen=True)
class PromptEstimate:
    """Sum len(str(content)), missing content='', then floor once by four, as source.

    Unicode codepoints; containers use Python repr, not JSON serialization or wire coercion.
    Excludes role/template/framing and schema outside messages. Not provider/model-bound,
    a complete input count, an upper bound, context admission, or actual billed usage.
    The caller chooses WHICH prompt stage to measure; the estimator never decorates it.
    """

    characters: CharacterCount
    tokens: EstimatedTokens
    basis: Literal["content_characters_div4"] = field(default="content_characters_div4", init=False)
