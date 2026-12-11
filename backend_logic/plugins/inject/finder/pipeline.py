import importlib.util
import sys
from pathlib import Path
from typing import Self

from backend_logic.plugins.inject.compose.contracts import FallbackState
from backend_logic.plugins.inject.contracts import (
    EventSink,
    InjectionInstallError,
    InjectionPlan,
)

from .container import Container
from .contracts import InstalledInjection
from .finder import InjectionFinder


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InjectionPlan) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _plan(self) -> InjectionPlan:
        if self.container.input is None:
            raise RuntimeError("installation requires a plan")
        return self.container.input

    def collect_planned_names(self) -> Self:
        plan = self._plan()
        names: set[str] = {add.target for add in plan.adds}
        for override in plan.overrides:
            names.update(f"{override.target}.{module}" for module in override.winners())
        for wrap in plan.wraps:
            names.add(f"{wrap.target}.run")
            names.update(f"{wrap.target}.{layer.module_basename}" for layer in wrap.layers)
        self.container.planned_names = frozenset(names)
        return self

    def check_core_root(self) -> Self:
        """The applications this process imports must be the ones the plan was checked on."""
        plan = self._plan()
        names = self.container.planned_names
        if names is None:
            raise RuntimeError("planned names were not collected")
        applications = {name.split(".")[0] for name in names}
        for application in sorted(applications):
            expected = (plan.core_root / application).resolve()
            module = sys.modules.get(application)
            spec = importlib.util.find_spec(application) if module is None else module.__spec__
            search = None if spec is None else spec.submodule_search_locations
            locations = [Path(entry).resolve() for entry in search or []]
            if expected not in locations:
                raise InjectionInstallError(
                    f"{application} is not imported from the plan's core root {plan.core_root}"
                )
        self.container.core_checked = True
        return self

    def check_not_imported(self) -> Self:
        names = self.container.planned_names
        if names is None:
            raise RuntimeError("planned names were not collected")
        imported = sorted(name for name in names if name in sys.modules)
        if imported:
            raise InjectionInstallError(
                f"planned modules were imported before injection: {', '.join(imported)}"
            )
        if any(isinstance(finder, InjectionFinder) for finder in sys.meta_path):
            raise InjectionInstallError("an injection plan is already installed in this process")
        return self

    def install(self, *, events: EventSink) -> Self:
        if not self.container.core_checked:
            raise RuntimeError("installation requires the core root check")
        fallback = FallbackState()
        sys.meta_path.insert(0, InjectionFinder(self._plan(), events=events, fallback=fallback))
        self.container.fallback = fallback
        return self

    def materialize(self) -> InstalledInjection:
        if self.container.fallback is None:
            raise RuntimeError("installation is incomplete")
        return InstalledInjection(plan=self._plan(), fallback=self.container.fallback)
