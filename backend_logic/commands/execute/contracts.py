from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

from backend_logic.llm.evidence.journal.event.contracts import CommandInput, CommandResult
from backend_logic.plugins.contracts import PluginId
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue

from ..contracts import CommandName, ResultKind


@dataclass(frozen=True)
class SubmittedFile:
    """A file as the client sent it: base64 text, not yet decoded or size-checked."""

    name: str
    media_type: str
    data_base64: str = field(repr=False)


@dataclass(frozen=True)
class Submission:
    """The request body decoded by the transport, before admission against the descriptor:
    it may name unknown inputs, omit required ones or carry undecodable files."""

    values: Mapping[str, str] = field(repr=False)
    files: Mapping[str, SubmittedFile] = field(repr=False)


@dataclass(frozen=True)
class Input:
    session_id: SessionId
    # As named by the client; resolved against the admitted catalog first.
    command: str
    submission: Submission


@dataclass(frozen=True, repr=False)
class Executed:
    operation_id: str
    command: CommandName
    plugin_id: PluginId
    plugin_version: str
    result_kind: ResultKind
    result: dict[str, JsonValue]


class CommandLog(Protocol):
    """Session journal port (`command_input`, `command_result`); never receives input values
    or file bytes, only their metadata."""

    def record(self, entry: CommandInput | CommandResult, /) -> None: ...
