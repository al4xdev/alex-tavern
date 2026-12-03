from collections.abc import Awaitable, Callable
from typing import Self

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.json_snapshot import snapshot
from backend_logic.llm.request.messages.decode.run import run as decode_messages
from backend_logic.llm.request.schema_envelope.decode.run import run as decode_envelope
from backend_logic.llm.structured.admit.contracts import ValueOutput
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.run import run as call_model
from backend_logic.storage.files import JsonValue

from ..contracts import ModelInputError, Request
from ..ownership import AccessObserver, Binding, ModelAccess
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Request, *, binding: Binding) -> Self:
        pipe = cls()
        pipe.container.input = initial
        pipe.container.binding = binding
        return pipe

    def admit_scope_and_shape(self) -> Self:
        """Require present pipeline input/binding; positive non-bool int turn and budget,
        nonempty str session ID, nonempty messages list, outer envelope object containing
        object schema, in source SDK order. Missing pipeline data -> RuntimeError; bad
        public candidates -> fixed ModelInputError(turn/session/budget/messages/schema).
        Do not read host/client/state, require permission manifest, trim/coerce fields or
        pretend a valid metadata record proves a held lock/session/agency. Set admitted.
        Resource availability/client errors belong AFTER access observation to model owner.
        """
        initial, binding = self.container.input, self.container.binding
        if initial is None or binding is None:
            raise RuntimeError("SDK admission requires input and operation binding")
        if (
            isinstance(binding.turn_number, bool)
            or not isinstance(binding.turn_number, int)
            or binding.turn_number <= 0
        ):
            raise ModelInputError("turn")
        if not isinstance(binding.session_id, str) or not binding.session_id:
            raise ModelInputError("session")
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

    def record_access(self, *, observer: AccessObserver) -> Self:
        """Require admitted input/binding, use captured defaults (never current host).

        Detach raw json_schema.get('name','') via shared request.json_snapshot; absent ->
        empty audit name, explicit null/nonstring preserved. Project typed ModelAccess
        with plugin/session/turn/op/budget; pass tuple of nonempty configured secret VALUES
        privately to observer for required sanitization. Read defaults BEFORE observer,
        no client access until actual model owner. Call synchronous observer once; mark
        observed only on return. Do not catch/retry its error or confuse it with a grant.
        This port is not a journal implementation, and no config object crosses to plugin.
        """
        initial, binding = self.container.input, self.container.binding
        if (
            initial is None
            or binding is None
            or not self.container.admitted
            or not isinstance(initial.json_schema, dict)
        ):
            raise RuntimeError("SDK access observation requires admitted input and binding")
        defaults = binding.model.defaults
        access = ModelAccess(
            binding.plugin_id,
            binding.session_id,
            binding.turn_number,
            binding.operation_id,
            TokenCount(initial.max_tokens),
            snapshot(initial.json_schema.get("name", "")),
        )
        observer.model_call(
            access,
            sensitive_values=tuple(
                secret.value for secret in defaults.provider.secrets.values() if secret.value
            ),
        )
        self.container.observed = True
        return self

    def decode_payloads(self) -> Self:
        if self.container.input is None or not self.container.observed:
            raise RuntimeError("SDK payload admission requires observed access")
        self.container.messages = decode_messages(self.container.input.messages)
        self.container.response = decode_envelope(self.container.input.json_schema)
        return self

    def prepare_model(self) -> Self:
        initial, binding = self.container.input, self.container.binding
        if (
            initial is None
            or binding is None
            or self.container.messages is None
            or self.container.response is None
        ):
            raise RuntimeError("SDK model call requires admitted wire payloads")
        self.container.call = ModelInput(
            Fresh(
                self.container.messages,
                self.container.response,
                TokenCount(initial.max_tokens),
                None if initial.use_configured_language else "",
            ),
            Observation(
                binding.session_id,
                binding.turn_number,
                f"plugin:{binding.plugin_id}",
                "",
                binding.operation_id,
            ),
            2,
        )
        return self

    async def execute(self, *, sleep: Callable[[float], Awaitable[None]]) -> Self:
        if self.container.call is None or self.container.binding is None:
            raise RuntimeError("SDK execution requires prepared call and captured binding")
        self.container.output = await call_model(
            self.container.call, binding=self.container.binding.model, sleep=sleep
        )
        return self

    def materialize(self) -> JsonValue:
        output = self.container.output
        if output is None or not isinstance(output.exchange.admitted, ValueOutput):
            raise RuntimeError("SDK schema call did not produce admitted JSON")
        return output.exchange.admitted.value
