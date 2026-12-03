from dataclasses import dataclass
from typing import Literal

from backend_logic.roles.director.beat.contracts import DirectorBeatProposal
from backend_logic.sessions.state.contracts import SessionState

from .contracts import Input, SchemaExtension

type Stage = Literal["empty", "context", "schema", "called", "admitted"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    snapshot: SessionState | None = None
    extra_context: list[str] | None = None
    extension: SchemaExtension | None = None
    proposal: DirectorBeatProposal | None = None
    stage: Stage = "empty"
