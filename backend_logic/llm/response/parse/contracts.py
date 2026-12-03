from dataclasses import dataclass, field
from typing import Literal

from ...request.contracts import ResponseContract
from ...structured.admit.contracts import ObjectOutput, ValueOutput
from ..extract.contracts import ProviderContent


@dataclass(frozen=True, repr=False)
class Input:
    content: ProviderContent
    response: ResponseContract


@dataclass(frozen=True, repr=False)
class TextOutput:
    content: ProviderContent
    kind: Literal["text"] = field(default="text", init=False)


type Output = TextOutput | ObjectOutput | ValueOutput


class ContentError(ValueError):
    def __init__(self, code: Literal["json", "nonfinite", "depth"]) -> None:
        super().__init__(code)
        self.code = code
