import json
from collections.abc import Callable
from typing import Self

from backend_logic.llm.evidence.journal.event.contracts import CommandInput, CommandResult
from backend_logic.sessions.state.load import run as loading
from backend_logic.storage.files import FileStore, JsonValue

from ..catalog import run as cataloging
from ..contracts import Command, CommandContext, CommandError
from .container import Container
from .contracts import CommandLog, Executed, Input, Submission
from .request import run as admitting_request
from .request.contracts import Input as RequestInput


def _metadata(submission: Submission) -> dict[str, JsonValue]:
    """Source `log_metadata`: lengths and file labels of the submission, never its contents."""
    values: dict[str, JsonValue] = {
        name: {"characters": len(value)} for name, value in submission.values.items()
    }
    files: dict[str, JsonValue] = {
        name: {
            "name": item.name,
            "media_type": item.media_type,
            "encoded_characters": len(item.data_base64),
        }
        for name, item in submission.files.items()
    }
    return {"values": values, "files": files}


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("command execution requires input")
        return self.container.input

    def _command(self) -> Command:
        if self.container.command is None:
            raise RuntimeError("command execution requires the resolved command")
        return self.container.command

    def _opened(self) -> tuple[int, str]:
        turn_number, operation_id = self.container.turn_number, self.container.operation_id
        if turn_number is None or operation_id is None:
            raise RuntimeError("command execution requires an opened operation")
        return turn_number, operation_id

    def resolve(self) -> Self:
        """No lock yet: an unknown command never waits for (or reveals) the session."""
        name = self._input().command
        command = cataloging.run().find(name)
        if command is None:
            raise CommandError("command_not_found", f"Command /{name} is not available.")
        self.container.command = command
        return self

    def load(self, *, store: FileStore) -> Self:
        """Caller holds the session lock."""
        session_id = self._input().session_id
        state = loading.run(session_id, store=store).state
        if state is None:
            raise CommandError("session_not_found", f"Session {session_id} was not found.")
        self.container.state = state
        return self

    def open_operation(self, *, new_operation_id: Callable[[], str]) -> Self:
        """The command shares the number the next turn will have, as in the source."""
        state = self.container.state
        if state is None:
            raise RuntimeError("an operation opens on the loaded session")
        self.container.turn_number = state.history.current_turn_number + 1
        self.container.operation_id = new_operation_id()
        return self

    def record_input(self, *, log: CommandLog) -> Self:
        initial, command = self._input(), self._command()
        turn_number, operation_id = self._opened()
        log.record(
            CommandInput(
                initial.session_id,
                turn_number,
                operation_id,
                command.descriptor.name,
                command.plugin_id,
                command.plugin_version,
                _metadata(initial.submission),
            )
        )
        return self

    async def invoke(self, *, log: CommandLog) -> Self:
        """Admit the request, run the handler and check its JSON object.

        Every failure, cancellation included, is recorded as an error result before it
        propagates. A CommandError reaches the client verbatim; anything else is the
        transport's `command_failed`.
        """
        initial, command, state = self._input(), self._command(), self.container.state
        turn_number, operation_id = self._opened()
        if state is None:
            raise RuntimeError("the handler runs on the loaded session")
        try:
            request = admitting_request.run(
                RequestInput(command.descriptor.inputs, initial.submission)
            )
            result = await command.handler(
                request, CommandContext(initial.session_id, turn_number, operation_id, state)
            )
            # Plugin code is trusted but not type-checked by this process: hold the contract.
            if not isinstance(result, dict):
                raise TypeError("command handler must return an object")
            json.dumps(result, ensure_ascii=False)
        except BaseException as error:
            log.record(
                CommandResult(
                    initial.session_id,
                    turn_number,
                    operation_id,
                    command.descriptor.name,
                    command.plugin_id,
                    command.plugin_version,
                    "error",
                    command.descriptor.result_kind,
                    type(error).__name__,
                    str(error) or repr(error),
                )
            )
            raise
        self.container.request = request
        self.container.output = Executed(
            operation_id,
            command.descriptor.name,
            command.plugin_id,
            command.plugin_version,
            command.descriptor.result_kind,
            result,
        )
        return self

    def record_success(self, *, log: CommandLog) -> Self:
        initial, command, output = self._input(), self._command(), self.container.output
        turn_number, operation_id = self._opened()
        if output is None:
            raise RuntimeError("a success is recorded after the handler returned")
        log.record(
            CommandResult(
                initial.session_id,
                turn_number,
                operation_id,
                command.descriptor.name,
                command.plugin_id,
                command.plugin_version,
                "ok",
                command.descriptor.result_kind,
                None,
                None,
            )
        )
        return self

    def materialize(self) -> Executed:
        if self.container.output is None:
            raise RuntimeError("command execution is incomplete")
        return self.container.output
