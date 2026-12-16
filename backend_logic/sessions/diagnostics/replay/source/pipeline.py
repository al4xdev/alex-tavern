from typing import Literal, Self

from backend_logic.llm.evidence.journal.contracts import JOURNAL_FORMAT_VERSION, JournalLine
from backend_logic.llm.evidence.journal.decode.contracts import Input as DecodeInput
from backend_logic.llm.evidence.journal.decode.run import run as decode_request
from backend_logic.llm.evidence.journal.read.page.contracts import Input as PageInput
from backend_logic.llm.evidence.journal.read.page.run import run as read_page
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import ReplayError
from ..hashing import payload_hash
from .container import Container
from .contracts import Input, Source


def _matches(line: JournalLine, *, agent: str, turn_number: int | None) -> bool:
    # One line per PHYSICALLY dispatched attempt: post_dispatch follows every send,
    # including failed ones, exactly like the source's one-entry-per-attempt log.
    turn = line.get("turn_number")
    return (
        line.get("evidence_version") == JOURNAL_FORMAT_VERSION
        and line.get("kind") == "llm_attempt"
        and line.get("phase") == "post_dispatch"
        and line.get("agent") == agent
        and (turn_number is None or (type(turn) is int and turn == turn_number))
        and isinstance(line.get("request"), dict)
    )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def take_archive(self) -> Self:
        """Archive branch: selector must agree with the archive; hash must verify."""
        initial = self.container.input
        if initial is None or initial.archived is None:
            raise RuntimeError("Archive selection requires an archived source")
        archived = initial.archived
        if initial.occurrence != -1 or archived.agent != initial.agent:
            raise ReplayError("Archived replay source does not match the requested selector")
        if initial.turn_number is not None and archived.turn_number != initial.turn_number:
            raise ReplayError("Archived replay source turn does not match")
        body = archived.request.get("body") if isinstance(archived.request, dict) else None
        if payload_hash(body) != archived.payload_sha256:
            raise ReplayError("Archived replay payload hash does not match")
        self.container.agent = archived.agent
        self.container.turn_number = archived.turn_number
        self.container.request = archived.request
        return self

    async def read_log(self, *, store: FileStore, locks: LockRegistry) -> Self:
        """Log branch. Caller holds the session lock; the page reader takes the journal lock."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Log selection requires input")
        page = await read_page(PageInput(initial.session_id, 0, 1000), store=store, locks=locks)
        if page.next_offset is not None:
            raise ReplayError(
                "Replay source exceeds 1000 records; select a bounded experimental session"
            )
        self.container.candidates = tuple(
            line
            for line in page.entries
            if _matches(line, agent=initial.agent, turn_number=initial.turn_number)
        )
        return self

    def select_occurrence(self) -> Self:
        """Python indexing semantics: -1 is the latest matching attempt (source parity)."""
        initial, candidates = self.container.input, self.container.candidates
        if initial is None or candidates is None:
            raise RuntimeError("Occurrence selection requires candidates")
        if not candidates:
            raise ReplayError("No matching recorded LLM call")
        try:
            line = candidates[initial.occurrence]
        except IndexError:
            raise ReplayError("Recorded call occurrence out of range") from None
        turn = line.get("turn_number")
        if type(turn) is not int:
            raise ReplayError("Recorded production payload is incomplete")
        self.container.agent = initial.agent
        self.container.turn_number = turn
        self.container.request = line["request"]
        return self

    def decode(self, *, kind: Literal["log", "archive"]) -> Self:
        initial = self.container.input
        agent, turn = self.container.agent, self.container.turn_number
        if initial is None or agent is None or turn is None:
            raise RuntimeError("Source decoding requires a selected record")
        try:
            request = decode_request(DecodeInput(self.container.request))
        except ValueError:
            raise ReplayError("Recorded production payload is incomplete") from None
        self.container.source = Source(
            initial.archived.session_id if initial.archived is not None else initial.session_id,
            agent,
            turn,
            kind,
            request,
            payload_hash(request.body),
        )
        return self

    def materialize(self) -> Source:
        if self.container.source is None:
            raise RuntimeError("Replay source has not been selected")
        return self.container.source
