import contextlib
from collections.abc import Callable
from typing import Self

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.hooks.contracts import CrashPolicy
from backend_logic.plugins.hooks.contracts import Input as HooksInput
from backend_logic.plugins.hooks.pipeline import HookRegistry
from backend_logic.plugins.hooks.run import run as run_hooks
from backend_logic.plugins.journal.contracts import (
    AppendInput,
    PluginEvent,
    PluginEventKind,
)
from backend_logic.plugins.journal.run import run as run_journal
from backend_logic.plugins.manifest.contracts import HookName
from backend_logic.plugins.model.bind.run import run as bind_model
from backend_logic.plugins.model.contracts import Model
from backend_logic.plugins.model.ownership import AccessObserver, Binding, ModelAccess
from backend_logic.plugins.ordering.contracts import Input as OrderingInput
from backend_logic.plugins.ordering.run import run as order_plugins
from backend_logic.runtime.application.capture.run import run as capture_model_binding
from backend_logic.runtime.application.contracts import (
    RuntimeState,
    RuntimeUnavailableError,
)
from backend_logic.runtime.providers.contracts import Provider, Registry
from backend_logic.runtime.providers.register.contracts import Input as RegisterInput
from backend_logic.runtime.providers.register.run import run as register_provider
from backend_logic.sessions.compaction.contracts import Clock
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.turn.execute.contracts import TurnHooks
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .container import Container
from .contracts import Input, InstalledPlugin


class _ModelAccessObserver(AccessObserver):
    def model_call(self, access: ModelAccess, *, sensitive_values: tuple[str, ...]) -> None:
        del access, sensitive_values


class _SDK:
    def __init__(
        self,
        plugin_id: PluginId,
        hooks: HookRegistry,
        register_provider_fn: Callable[[Provider], None],
        model_for_fn: Callable[[PluginId, SessionId, int], Model],
    ) -> None:
        self._plugin_id = plugin_id
        self._hooks = hooks
        self._register_provider_fn = register_provider_fn
        self._model_for_fn = model_for_fn

    @property
    def plugin_id(self) -> PluginId:
        return self._plugin_id

    @property
    def hooks(self) -> HookRegistry:
        return self._hooks

    def register_provider(self, provider: Provider) -> None:
        self._register_provider_fn(provider)

    def model_for(self, *, session_id: SessionId, turn_number: int) -> Model:
        return self._model_for_fn(self._plugin_id, session_id, turn_number)


class PluginHost:
    def __init__(
        self,
        *,
        store: FileStore,
        locks: LockRegistry,
        clock: Clock,
        installed: tuple[InstalledPlugin, ...],
        experience_order: tuple[PluginId, ...],
    ) -> None:
        self._store = store
        self._locks = locks
        self._clock = clock
        self._installed = installed
        self._experience_order = experience_order
        self._registry: Registry | None = None
        self._runtime: RuntimeState | None = None
        self._loaded_plugins: list[InstalledPlugin] = []
        self._access_observer = _ModelAccessObserver()

        self.hooks: HookRegistry = run_hooks(HooksInput(on_failure=self._on_hook_failure))
        self.loaded: list[PluginId] = []
        self.failed: list[PluginId] = []

    @property
    def disabled_for_boot(self) -> set[PluginId]:
        return self.hooks.disabled_for_boot

    def boot(self, initial: Registry) -> None:
        self._registry = initial
        self.loaded.clear()
        self.failed.clear()
        self._loaded_plugins.clear()

        ordered = order_plugins(
            OrderingInput(
                manifests=tuple(plugin.manifest for plugin in self._installed),
                experience_order=self._experience_order,
            )
        ).ordered
        by_id = {plugin.manifest.plugin_id: plugin for plugin in self._installed}

        for manifest in ordered:
            plugin = by_id[manifest.plugin_id]
            plugin_id = manifest.plugin_id
            sdk = _SDK(
                plugin_id=plugin_id,
                hooks=self.hooks,
                register_provider_fn=self._register_provider,
                model_for_fn=self._model_for,
            )
            try:
                plugin.setup(sdk)
            except Exception as error:
                self.hooks.remove_plugin(plugin_id)
                self.failed.append(plugin_id)
                self._record_event(
                    plugin_id=plugin_id,
                    kind="setup_failed",
                    error=error,
                )
            else:
                self.loaded.append(plugin_id)
                self._loaded_plugins.append(plugin)
                self._record_event(
                    plugin_id=plugin_id,
                    kind="loaded",
                )

    async def cleanup_failed_setups(self) -> Registry:
        if self._registry is None:
            raise RuntimeError("Plugin host has not booted")
        for plugin_id in self.failed:
            self.hooks.remove_plugin(plugin_id)
        return self._registry

    def bind_host(self, runtime: RuntimeState) -> None:
        self._runtime = runtime

    async def shutdown(self) -> None:
        for plugin in reversed(self._loaded_plugins):
            plugin_id = plugin.manifest.plugin_id
            if plugin.teardown is not None:
                with contextlib.suppress(Exception):
                    await plugin.teardown()
            self.hooks.remove_plugin(plugin_id)
            self._record_event(
                plugin_id=plugin_id,
                kind="unloaded",
            )
        self._loaded_plugins.clear()
        self.loaded.clear()

    def build_turn_hooks(self) -> TurnHooks:
        return TurnHooks(
            input_filter=self.hooks.as_input_filter(),
            output_filter=self.hooks.as_output_filter(),
            narrator_context=self.hooks.run_narrator_context,
            narrator_schema=self.hooks.run_narrator_schema,
            narrator_call=self.hooks.run_narrator_call,
            narrator_output=self.hooks.run_narrator_output,
            narrator_result=self.hooks.run_narrator_result,
            character_call=self.hooks.run_character_call,
            character_output=self.hooks.run_character_output,
            turn_before_commit=self.hooks.run_turn_before_commit,
            turn_after_commit=self.hooks.run_turn_after_commit,
        )

    def _register_provider(self, provider: Provider) -> None:
        if self._registry is None:
            raise RuntimeError("Plugin host has not booted")
        self._registry = register_provider(
            RegisterInput(registry=self._registry, provider=provider)
        )

    def _model_for(self, plugin_id: PluginId, session_id: SessionId, turn_number: int) -> Model:
        if self._runtime is None:
            raise RuntimeUnavailableError()
        model_binding = capture_model_binding(self._runtime)
        binding = Binding(
            plugin_id=plugin_id,
            session_id=session_id,
            turn_number=turn_number,
            operation_id=None,
            model=model_binding,
        )
        return bind_model(binding, observer=self._access_observer)

    def _on_hook_failure(
        self,
        plugin_id: PluginId,
        hook: HookName,
        policy: CrashPolicy,
        error: Exception,
        /,
    ) -> None:
        del policy
        if hook == "engine.input":
            self._record_event(
                plugin_id=plugin_id,
                kind="input_filter_failed",
                hook=hook,
                error=error,
            )
            return
        if hook == "engine.output":
            self._record_event(
                plugin_id=plugin_id,
                kind="output_filter_failed",
                hook=hook,
                error=error,
            )
            return
        self._record_event(
            plugin_id=plugin_id,
            kind="crashed",
            hook=hook,
            error=error,
        )
        self._record_event(
            plugin_id=plugin_id,
            kind="disabled_for_boot",
            hook=hook,
            error=error,
        )

    def _record_event(
        self,
        *,
        plugin_id: PluginId,
        kind: PluginEventKind,
        hook: str | None = None,
        error: Exception | None = None,
    ) -> None:
        event = PluginEvent(
            timestamp=self._clock(),
            plugin_id=plugin_id,
            kind=kind,
            hook=hook,
            error_type=type(error).__name__ if error is not None else None,
            detail=str(error) if error is not None else "",
        )
        run_journal(AppendInput(event=event), store=self._store)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()
        self._host: PluginHost | None = None

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def build(self) -> Self:
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Plugin runtime requires input")
        self._host = PluginHost(
            store=initial.store,
            locks=initial.locks,
            clock=initial.clock,
            installed=initial.plugins,
            experience_order=initial.experience_order,
        )
        self.container.stage = "built"
        return self

    def materialize(self) -> PluginHost:
        if self.container.stage != "built" or self._host is None:
            raise RuntimeError("Plugin runtime has not been built")
        return self._host
