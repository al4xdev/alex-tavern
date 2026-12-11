from collections.abc import Awaitable, Callable
from typing import Self

from backend_logic.extensions.scope import ScopeUnavailableError, Slot, current

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.json_snapshot import snapshot
from backend_logic.llm.request.messages.decode.run import run as decode_messages
from backend_logic.llm.request.schema_envelope.decode.run import run as decode_envelope
from backend_logic.llm.structured.admit.contracts import ValueOutput
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.journal.sink import JournalSink
from backend_logic.runtime.application.capture.run import run as capture_binding
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.run import run as call_model
from backend_logic.storage.files import JsonValue

from .. import runtimes
from ..contracts import ModelInputError, Request
from .container import Captured, Container

# Every plugin model call of one operation shares the binding the first one captured.
_captured: Slot[Captured] = Slot("dev.alex-tavern.model.binding")


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Request, *, plugin_id: PluginId) -> Self:
        pipe = cls()
        pipe.container.input = initial
        pipe.container.plugin_id = plugin_id
        return pipe

    def admit_scope(self) -> Self:
        """Require a running session operation that has loaded its session.

        The turn number is the operation's (the next turn number, positive); before the
        operation's locked load there is none and the call is refused, as the Source refused
        a hook context without a positive turn number.
        """
        try:
            scope = current()
        except ScopeUnavailableError as error:
            raise ModelInputError("scope") from error
        turn_number = scope.turn_number
        if turn_number is None or turn_number <= 0:
            raise ModelInputError("turn")
        self.container.scope = scope
        self.container.turn_number = turn_number
        return self

    def admit_shape(self) -> Self:
        """Source SDK order: positive non-bool budget, nonempty message list, outer envelope
        object holding an object `schema`. Contents are admitted later, after observation."""
        initial = self.container.input
        if initial is None or self.container.scope is None:
            raise RuntimeError("Plugin model admission requires input and scope")
        if (
            isinstance(initial.max_tokens, bool)
            or not isinstance(initial.max_tokens, int)
            or initial.max_tokens <= 0
        ):
            raise ModelInputError("budget")
        if not isinstance(initial.messages, list) or not initial.messages:
            raise ModelInputError("messages")
        if not isinstance(initial.json_schema, dict) or not isinstance(
            initial.json_schema.get("schema"), dict
        ):
            raise ModelInputError("schema")
        self.container.admitted = True
        return self

    def capture(self) -> Self:
        """Reuse the operation's binding, or capture it from the serving runtime now.

        The core captures its own bindings at operation entry; a plugin binding is captured
        at the first plugin call of the operation (no plugin knows earlier that it will
        call), then fixed for the rest of the operation so a configuration change cannot
        retarget it midway.
        """
        if not self.container.admitted:
            raise RuntimeError("Plugin model capture requires admitted input")
        if not _captured.is_set():
            runtime = runtimes.active()
            _captured.set(Captured(capture_binding(runtime), runtime.paths.data_root))
        self.container.captured = _captured.get()
        return self

    def record_access(self) -> Self:
        """Journal one `permission_access` event (`model.call`) with the Source details.

        The journal redacts details before writing. Failure stops the call before the
        model; nothing is retried here.
        """
        initial, plugin_id = self.container.input, self.container.plugin_id
        scope, captured = self.container.scope, self.container.captured
        if (
            initial is None
            or plugin_id is None
            or scope is None
            or captured is None
            or not isinstance(initial.json_schema, dict)
        ):
            raise RuntimeError("Plugin model access requires admitted input and a binding")
        details: dict[str, JsonValue] = {
            "permission": "model.call",
            "session_id": scope.session_id,
            "turn_number": self.container.turn_number,
            # Source: hook_context.get("operation_id", ""); absent stays an empty string.
            "operation_id": "" if scope.operation_id is None else scope.operation_id,
            "max_tokens": initial.max_tokens,
            "schema": snapshot(initial.json_schema.get("name", "")),
        }
        JournalSink(captured.data_root).event(plugin_id, "permission_access", details)
        self.container.observed = True
        return self

    def decode_payloads(self) -> Self:
        initial = self.container.input
        if initial is None or not self.container.observed:
            raise RuntimeError("Plugin model payload admission requires observed access")
        self.container.messages = decode_messages(initial.messages)
        self.container.response = decode_envelope(initial.json_schema)
        return self

    def prepare_model(self) -> Self:
        initial, plugin_id, scope = (
            self.container.input,
            self.container.plugin_id,
            self.container.scope,
        )
        turn_number = self.container.turn_number
        messages, response = self.container.messages, self.container.response
        if (
            initial is None
            or plugin_id is None
            or scope is None
            or turn_number is None
            or messages is None
            or response is None
        ):
            raise RuntimeError("Plugin model call requires admitted wire payloads")
        self.container.call = ModelInput(
            Fresh(
                messages,
                response,
                TokenCount(initial.max_tokens),
                None if initial.use_configured_language else "",
            ),
            Observation(
                scope.session_id, turn_number, f"plugin:{plugin_id}", "", scope.operation_id
            ),
            # Source call_agent default of two generation retries; the logical call owns
            # their classification. No semantic repair loop lives here.
            2,
        )
        return self

    async def execute(self, *, sleep: Callable[[float], Awaitable[None]]) -> Self:
        call, captured = self.container.call, self.container.captured
        if call is None or captured is None:
            raise RuntimeError("Plugin model execution requires a prepared call and binding")
        self.container.output = await call_model(call, binding=captured.binding, sleep=sleep)
        return self

    def materialize(self) -> JsonValue:
        output = self.container.output
        if output is None or not isinstance(output.exchange.admitted, ValueOutput):
            raise RuntimeError("Plugin model call did not produce admitted JSON")
        return output.exchange.admitted.value
