"""The meta-path finder and the loader that replaces `P.run.run` by its composition."""

import importlib
import importlib.abc
import importlib.machinery
import importlib.util
from collections.abc import Sequence
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType

from backend_logic.plugins.inject.compose.contracts import FallbackState, Wrapper
from backend_logic.plugins.inject.compose.contracts import Input as CompositionInput
from backend_logic.plugins.inject.compose.run import run as compose
from backend_logic.plugins.inject.contracts import (
    EventSink,
    InjectionPlan,
    PlannedAdd,
    PlannedWrap,
    WrapLayer,
)


class WrapLoader(importlib.abc.Loader):
    """Executes the base run module, then binds `run` to the composed wrappers.

    The replacement happens inside exec_module, so no importer ever receives the module with
    the unwrapped run. Wrapper modules load as `P.run__wrap__<namespace>`, so their relative
    imports resolve inside `P`; they must not import `P.run` themselves.
    """

    def __init__(
        self,
        base: importlib.abc.Loader,
        wrap: PlannedWrap,
        *,
        events: EventSink,
        fallback: FallbackState,
    ) -> None:
        self._base = base
        self._wrap = wrap
        self._events = events
        self._fallback = fallback

    def create_module(self, spec: ModuleSpec) -> ModuleType | None:
        return self._base.create_module(spec)

    def exec_module(self, module: ModuleType) -> None:
        self._base.exec_module(module)
        # Wrap targets always bind `run`; the attribute is read and replaced by that name.
        attribute = "run"
        original: object = getattr(module, attribute, None)
        wrappers: list[Wrapper] = []
        for layer in self._wrap.layers:
            wrap_module = importlib.import_module(f"{self._wrap.target}.{layer.module_basename}")
            wrap: object = getattr(wrap_module, "wrap", None)
            wrappers.append(Wrapper(layer.plugin_id, wrap, layer.on_error))
        composed = compose(
            CompositionInput(self._wrap.target, original, tuple(wrappers)),
            events=self._events,
            fallback=self._fallback,
        )
        setattr(module, attribute, composed)


def _file_spec(fullname: str, path: Path) -> ModuleSpec | None:
    return importlib.util.spec_from_file_location(fullname, path)


class InjectionFinder(importlib.abc.MetaPathFinder):
    """Answers only for planned names; everything else falls through to the normal finders.

    - add `P`: the plugin directory is the package (`P.__path__ == [plugin dir]`).
    - override `P`: each overridden `P.m` loads from the winning layer's `m.py`; `P.__path__`
      is untouched, so overlay directories never contribute any other module (a plugin's own
      `wrap.py` next to its overrides is not `P.wrap`). This equals the projection, where only
      the overridden files are written into `P/`.
    - wrap `P`: `P.run` keeps its (possibly overridden) spec with a WrapLoader around its loader.
    - `P.run__wrap__<namespace>`: the plugin's `P/wrap.py`.
    """

    def __init__(self, plan: InjectionPlan, *, events: EventSink, fallback: FallbackState) -> None:
        self._events = events
        self._fallback = fallback
        self._adds: dict[str, PlannedAdd] = {add.target: add for add in plan.adds}
        self._overridden: dict[str, Path] = {
            f"{override.target}.{module}": path
            for override in plan.overrides
            for module, path in override.winners().items()
        }
        self._wrapped_runs: dict[str, PlannedWrap] = {
            f"{wrap.target}.run": wrap for wrap in plan.wraps
        }
        self._wrap_modules: dict[str, WrapLayer] = {
            f"{wrap.target}.{layer.module_basename}": layer
            for wrap in plan.wraps
            for layer in wrap.layers
        }

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None,
        target: ModuleType | None = None,
        /,
    ) -> ModuleSpec | None:
        layer = self._wrap_modules.get(fullname)
        if layer is not None:
            return _file_spec(fullname, layer.wrap_file)

        overridden = self._overridden.get(fullname)
        wrap = self._wrapped_runs.get(fullname)
        if wrap is not None:
            spec = (
                importlib.machinery.PathFinder.find_spec(fullname, path)
                if overridden is None
                else _file_spec(fullname, overridden)
            )
            if spec is None or spec.loader is None:
                return None
            spec.loader = WrapLoader(
                spec.loader, wrap, events=self._events, fallback=self._fallback
            )
            return spec
        if overridden is not None:
            return _file_spec(fullname, overridden)

        add = self._adds.get(fullname)
        if add is not None:
            return importlib.util.spec_from_file_location(
                fullname,
                add.directory / "__init__.py",
                submodule_search_locations=[str(add.directory)],
            )
        return None
