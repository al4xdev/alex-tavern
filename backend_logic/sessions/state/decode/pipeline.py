from typing import Self

from ..admit import run as admitting
from ..admit.contracts import Input as AdmitInput
from ..contracts import SessionState
from ..schema import SESSION_SCHEMA_VERSION
from ..wire.state import decode_state
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def confirm_version(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Session version confirmation requires a document")
        document = self.container.input.document
        if not isinstance(document, dict):
            raise ValueError("Session document must be an object")
        version = document.get("schema_version")
        if type(version) is not int or version != SESSION_SCHEMA_VERSION:
            raise ValueError("Unsupported session schema")
        return self

    def decode_current_record(self) -> Self:
        """Require input; admit the exact current shape of state and snapshots, no effects.

        No omission defaults, coercion, old-schema fallback or model calls (sessions/state/
        wire). Cross-field domain admission follows in `admit_domain`.
        """
        if self.container.input is None:
            raise RuntimeError("Session decoding requires a document")
        self.container.state = decode_state(self.container.input.document, "state")
        return self

    def admit_domain(self) -> Self:
        """Require decoded state; Source load-path domain checks (sessions/state/admit)."""
        if self.container.state is None:
            raise RuntimeError("Session domain admission requires decoded state")
        admitting.run(AdmitInput(self.container.state))
        self.container.admitted = True
        return self

    def confirm_identity(self) -> Self:
        """Require decoded state; reject file/document identity disagreement explicitly.

        This is a confinement invariant, not a claim that the original loader checked it.
        Never redirect a read or rename a loaded session to make its identity agree.
        """
        if self.container.input is None or self.container.state is None:
            raise RuntimeError("Session identity confirmation requires decoded state")
        if self.container.state.session_id != self.container.input.expected_identity:
            raise ValueError("Stored session identity does not match requested identity")
        return self

    def materialize(self) -> SessionState:
        if self.container.state is None or not self.container.admitted:
            raise RuntimeError("Session decoding has no admitted state")
        return self.container.state
