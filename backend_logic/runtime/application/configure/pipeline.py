from typing import Self

from backend_logic.storage.files import PublicationStatus

from ...config.active.run import run as select_active
from ...config.update.contracts import Effects, UpdateError
from ...config.update.run import run as persist_configuration
from ..contracts import ConfigurationBinding, RuntimeState, RuntimeUnavailableError
from .container import Container
from .contracts import Input, Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input, *, runtime: RuntimeState) -> Self:
        pipe = cls()
        pipe.container.input = initial
        pipe.container.runtime = runtime
        return pipe

    def require_available(self) -> Self:
        runtime = self.container.runtime
        if runtime is None:
            raise RuntimeError("Runtime configuration requires owner")
        if not runtime.lifetime.available or runtime.client.is_closed:
            raise RuntimeUnavailableError()
        return self

    def persist(self) -> Self:
        self.container.stage = "persist"
        initial, runtime = self.container.input, self.container.runtime
        if initial is None or runtime is None:
            raise RuntimeError("Configuration persistence requires runtime and submission")
        try:
            self.container.saved = persist_configuration(
                initial.submission,
                store=runtime.store,
                registry=runtime.current.registry.specifications(),
                lock=runtime.config_lock,
            )
        except UpdateError as error:
            self.container.effects = error.effects
            raise
        saved = self.container.saved
        self.container.effects = Effects(saved.creation_receipt, saved.receipt)
        return self

    def prepare_binding(self) -> Self:
        self.container.stage = "binding"
        saved, runtime = self.container.saved, self.container.runtime
        if saved is None or runtime is None:
            raise RuntimeError("Runtime binding requires completed persistence")
        self.container.binding = ConfigurationBinding(
            saved.configuration, select_active(saved.configuration), runtime.current.registry
        )
        return self

    def publish(self) -> Self:
        """Under owning config RLock, replace ONLY runtime.current with complete binding.

        Require saved durable receipt/effects and prepared binding; keep client/plugins,
        store/locks/lifetime/sink and ALL prior ModelBindings unchanged. No rebind_host or
        provider boot/default/revalidation. Set stage publish before effects, published
        True after assignment. This corrects source's three separately visible fields;
        it cannot roll back an earlier disk publication if preparation/result fails.
        """
        self.container.stage = "publish"
        runtime, saved = self.container.runtime, self.container.saved
        effects, binding = self.container.effects, self.container.binding
        if runtime is None or saved is None or effects is None or binding is None:
            raise RuntimeError("Runtime publication requires saved configuration and binding")
        if (
            saved.publication is not PublicationStatus.DURABLE
            or saved.receipt.status is not PublicationStatus.DURABLE
            or effects.replacement is not saved.receipt
            or effects.creation is not saved.creation_receipt
            or binding.stored is not saved.configuration
            or binding.registry is not runtime.current.registry
        ):
            raise RuntimeError("Runtime publication requires matching durable effects and binding")
        runtime.current = binding
        self.container.published = True
        return self

    def materialize(self) -> Output:
        self.container.stage = "result"
        if not self.container.published or self.container.effects is None:
            raise RuntimeError("Runtime change result requires publication and effects")
        return Output(self.container.effects)
