import asyncio
from collections.abc import Callable
from typing import Self

import httpx

from backend_logic.llm.call.contracts import Input as CallInput
from backend_logic.llm.call.contracts import Observation, Recorded
from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.llm.call.run import run as call_model
from backend_logic.llm.request.contracts import ClientRelativeEndpoint, PreparedRequest
from backend_logic.llm.target.contracts import EffectiveTarget
from backend_logic.llm.target.contracts import Input as TargetInput
from backend_logic.runtime.application.contracts import ModelBinding, RuntimeUnavailableError
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ...errors import SessionNotFoundError
from ...state.load.run import run as load_state
from .container import Container
from .contracts import Draw, Input, Output, ReplayError
from .hashing import payload_hash
from .source.contracts import Input as SourceInput
from .source.run import run as select_source
from .variant.contracts import Input as VariantInput
from .variant.run import run as edit_variant


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input, *, binding: ModelBinding) -> Self:
        """Declared factor ranges (source ReplayCallRequest) fail before any lock or I/O."""
        if not 1 <= len(initial.agent) <= 256:
            raise ReplayError("agent must contain 1..256 characters")
        if initial.turn_number is not None and initial.turn_number < 0:
            raise ReplayError("turn_number must be >= 0")
        if not 1 <= initial.runs <= 5:
            raise ReplayError("runs must be in 1..5")
        if not 0 <= initial.max_tokens <= 131072:
            raise ReplayError("max_tokens must be in 0..131072")
        if any(
            len(text) > 65536
            for text in (initial.append_to_system, initial.replace_old, initial.replace_new)
        ):
            raise ReplayError("Replay edit texts are limited to 65536 characters")
        archived = initial.recorded_source
        if archived is not None and (
            not 1 <= len(archived.session_id) <= 128
            or not 1 <= len(archived.agent) <= 256
            or archived.turn_number < 0
            or len(archived.payload_sha256) != 64
            or any(char not in "0123456789abcdef" for char in archived.payload_sha256)
        ):
            raise ReplayError("Archived replay source is invalid")
        pipe = cls()
        pipe.container.input = initial
        pipe.container.binding = binding
        return pipe

    def require_session(self, *, store: FileStore) -> Self:
        """Caller holds the session lock for the WHOLE replay (source parity)."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Replay requires input")
        if load_state(initial.session_id, store=store).state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.exists = True
        return self

    async def select(self, *, store: FileStore, locks: LockRegistry) -> Self:
        initial = self.container.input
        if initial is None or self.container.exists is not True:
            raise RuntimeError("Replay source selection requires an existing session")
        self.container.source = await select_source(
            SourceInput(
                initial.session_id,
                initial.agent,
                initial.turn_number,
                initial.occurrence,
                initial.recorded_source,
            ),
            store=store,
            locks=locks,
        )
        return self

    def check_target(self) -> Self:
        """Old adapted bodies are not canonical cross-provider input: refuse, never adapt.

        Captured defaults (not a fresh config read) must equal the recorded provider,
        model, endpoint and thinking mode. Endpoint POLICY is re-checked by the call.
        """
        initial, binding, source = (
            self.container.input,
            self.container.binding,
            self.container.source,
        )
        if initial is None or binding is None or source is None:
            raise RuntimeError("Target check requires a selected source")
        if not binding.lifetime.available or binding.client.is_closed:
            raise RuntimeUnavailableError()
        active = binding.defaults.provider
        recorded = source.request
        if recorded.provider != active.name or recorded.model != active.settings.model:
            raise ReplayError("Replay requires the recorded provider and model to remain active")
        if recorded.api_base != active.settings.api_base:
            raise ReplayError("Replay requires the recorded endpoint to remain active")
        if recorded.thinking_enabled != active.extension.thinking_enabled:
            raise ReplayError("Replay requires the recorded thinking mode to remain active")
        if initial.transport == "curl" and isinstance(recorded.destination, ClientRelativeEndpoint):
            raise ReplayError("Curl replay requires an absolute recorded endpoint")
        self.container.target_checked = True
        return self

    def prepare_variant(self) -> Self:
        initial, source = self.container.input, self.container.source
        if initial is None or source is None or self.container.target_checked is not True:
            raise RuntimeError("Variant preparation requires a checked source")
        recorded = source.request
        variant = edit_variant(
            VariantInput(
                recorded,
                initial.append_to_system,
                initial.replace_old,
                initial.replace_new,
                initial.max_tokens,
            )
        )
        self.container.recorded = Recorded(
            PreparedRequest(
                EffectiveTarget(
                    recorded.provider,
                    recorded.model,
                    recorded.api_base,
                    recorded.thinking_enabled,
                ),
                recorded.destination,
                variant.body,
                variant.messages,
                variant.output_tokens,
                recorded.envelope,
            ),
            recorded.response,
        )
        self.container.payload_sha256 = payload_hash(variant.body)
        return self

    async def dispatch(
        self, *, client: httpx.AsyncClient, new_operation_id: Callable[[], str]
    ) -> Self:
        """All draws run concurrently and ALL finish/log before a failure is reported.

        Each draw is one logical call with retries=0 and its own operation id; gather
        keeps planned order. Evidence goes to the same journal under a distinct agent
        ("{transport}-replay:{agent}") so later selections never pick a replay draw.
        """
        initial, binding, source, recorded = (
            self.container.input,
            self.container.binding,
            self.container.source,
            self.container.recorded,
        )
        if initial is None or binding is None or source is None or recorded is None:
            raise RuntimeError("Replay dispatch requires a prepared variant")
        active = binding.defaults.provider
        operation = f"replay:{new_operation_id()}"

        async def draw(index: int) -> CallOutput:
            return await call_model(
                CallInput(
                    TargetInput(
                        binding.defaults,
                        recorded.request.target.model,
                        recorded.request.target.api_base,
                        active.extension.thinking_enabled,
                    ),
                    recorded,
                    Observation(
                        initial.session_id,
                        source.turn_number,
                        f"{initial.transport}-replay:{initial.agent}",
                        "",
                        f"{operation}:{index + 1}",
                    ),
                    0,
                ),
                registry=binding.registry,
                client=client,
                sink=binding.sink,
            )

        results = await asyncio.gather(
            *(draw(index) for index in range(initial.runs)), return_exceptions=True
        )
        draws: list[Draw] = []
        for result in results:
            if isinstance(result, BaseException):
                # Details stay in the sanitized journal; the reply carries no diagnostics.
                raise ReplayError("Replay provider call failed") from None
            content = str(result.exchange.extracted.content)
            draws.append(Draw(len(content), content))
        self.container.draws = tuple(draws)
        return self

    def materialize(self) -> Output:
        initial, binding, source, digest, draws = (
            self.container.input,
            self.container.binding,
            self.container.source,
            self.container.payload_sha256,
            self.container.draws,
        )
        if initial is None or binding is None or source is None or digest is None:
            raise RuntimeError("Replay result requires a prepared variant")
        if draws is None:
            raise RuntimeError("Replay result requires completed draws")
        return Output(
            source.agent,
            source.turn_number,
            source.request.model,
            binding.defaults.provider.settings.model,
            binding.defaults.provider.name,
            source.request.api_base,
            initial.transport,
            source.payload_sha256,
            source.session_id,
            source.kind,
            digest,
            draws,
        )
