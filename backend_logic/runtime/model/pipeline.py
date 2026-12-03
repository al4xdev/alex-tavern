from collections.abc import Awaitable, Callable
from typing import Self

from backend_logic.llm.call.contracts import Input as CallInput
from backend_logic.llm.call.contracts import Output
from backend_logic.llm.call.run import run as call_model
from backend_logic.llm.target.contracts import ApiBase, ModelName
from backend_logic.llm.target.contracts import Input as TargetInput

from ..application.contracts import ModelBinding, RuntimeUnavailableError
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input, *, binding: ModelBinding) -> Self:
        pipe = cls()
        pipe.container.input = initial
        pipe.container.binding = binding
        return pipe

    def prepare(self) -> Self:
        """Use captured defaults ONLY, no host/registry/config-file lookup or default reload.

        Require live lifetime/client before any model/evidence effect. Select effective
        model/base/thinking from those captured provider settings/extension, preserving
        empty model/base. Construct TargetInput/CallInput with unchanged request/metadata/
        retries. Existing logical call owns snapshots, authorization, evidence and retries.
        No permission audit, schema-envelope ingestion, role normalization or session I/O.
        """
        initial, binding = self.container.input, self.container.binding
        if initial is None or binding is None:
            raise RuntimeError("Configured model preparation requires input and captured binding")
        if not binding.lifetime.available or binding.client.is_closed:
            raise RuntimeUnavailableError()
        defaults = binding.defaults
        self.container.call = CallInput(
            TargetInput(
                defaults,
                ModelName(defaults.provider.settings.model),
                ApiBase(defaults.provider.settings.api_base),
                defaults.provider.extension.thinking_enabled,
            ),
            initial.request,
            initial.observation,
            initial.retries,
        )
        return self

    async def execute(self, *, sleep: Callable[[float], Awaitable[None]]) -> Self:
        binding, initial = self.container.binding, self.container.call
        if binding is None or initial is None:
            raise RuntimeError("Configured model execution requires prepared input")
        self.container.output = await call_model(
            initial,
            registry=binding.registry,
            client=binding.client,
            sink=binding.sink,
            sleep=sleep,
        )
        return self

    def materialize(self) -> Output:
        if self.container.output is None:
            raise RuntimeError("Configured model result requires completed logical call")
        return self.container.output
