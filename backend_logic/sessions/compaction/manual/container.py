from dataclasses import dataclass
from typing import Literal

from ...publish.contracts import Output as Publication
from ...state.contracts import SessionState
from ..prepare.preparation.contracts import Input as PreparationInput
from ..prepare.preparation.contracts import Output as Preparation
from ..prepare.progress.emitter import Emitter
from .contracts import Input, Output


@dataclass(repr=False)
class Container:
    stage: Literal[
        "empty",
        "loaded",
        "requested",
        "skipped",
        "prepared",
        "adopted",
        "published",
        "completed",
    ] = "empty"
    input: Input | None = None
    state: SessionState | None = None
    request: PreparationInput | None = None
    emitter: Emitter | None = None
    preparation: Preparation | None = None
    candidate: SessionState | None = None
    publication: Publication | None = None
    output: Output | None = None
