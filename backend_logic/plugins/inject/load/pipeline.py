import importlib
import traceback
from pathlib import Path
from typing import Self

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.inject.contracts import WrapContractError
from backend_logic.plugins.inject.finder.contracts import InstalledInjection
from backend_logic.plugins.package.contracts import AddFiles, OverrideFiles

from .container import Container
from .contracts import ImportBlamed, Imported, Output


def _summary(error: BaseException) -> str:
    return "".join(traceback.format_exception_only(error)).strip()


def _chain(error: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and current not in chain:
        chain.append(current)
        current = current.__cause__ or current.__context__
    return chain


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InstalledInjection) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _installed(self) -> InstalledInjection:
        if self.container.input is None:
            raise RuntimeError("eager import requires an installed plan")
        return self.container.input

    def list_modules(self) -> Self:
        """Every injected module, in plan order of the plugins that inject it."""
        modules: list[str] = []
        for package in self._installed().plan.plugins:
            for item in package.tree.injections:
                target = item.injection.target
                names: list[str]
                if isinstance(item, AddFiles):
                    names = [target]
                elif isinstance(item, OverrideFiles):
                    names = [target, *(f"{target}.{module}" for module in item.modules)]
                else:
                    names = [f"{target}.run"]
                modules.extend(name for name in names if name not in modules)
        self.container.modules = tuple(modules)
        return self

    def import_modules(self) -> Self:
        """Import in order; a failure leaves the process half-injected, so stop there."""
        if self.container.modules is None:
            raise RuntimeError("eager import requires the module list")
        imported: list[str] = []
        for name in self.container.modules:
            try:
                importlib.import_module(name)
            except Exception as error:
                self.container.failed_module = name
                self.container.error = error
                break
            imported.append(name)
        self.container.imported = tuple(imported)
        return self

    def blame(self) -> Self:
        """Blame the deepest plugin frame (or the plugin a WrapContractError names).

        Without a plugin frame the failing module's own injectors are blamed together: the
        core cannot be at fault for a module that only fails to import under injection.
        """
        error = self.container.error
        module = self.container.failed_module
        if error is None or module is None:
            raise RuntimeError("blame requires a failed import")
        plan = self._installed().plan
        roots = [(package.manifest.plugin_id, package.root.resolve()) for package in plan.plugins]
        for link in _chain(error):
            if isinstance(link, WrapContractError):
                self.container.blame = ImportBlamed(
                    module, (link.plugin_id,), type(link).__name__, None, str(link)
                )
                return self
            paths = [
                (frame.filename, frame.lineno) for frame in traceback.extract_tb(link.__traceback__)
            ]
            if isinstance(link, SyntaxError) and link.filename is not None:
                paths.append((link.filename, link.lineno))
            for filename, line in reversed(paths):
                path = Path(filename).resolve()
                for plugin_id, root in roots:
                    if path.is_relative_to(root):
                        self.container.blame = ImportBlamed(
                            module,
                            (plugin_id,),
                            type(error).__name__,
                            f"{path.relative_to(root)}:{line}",
                            _summary(error),
                        )
                        return self
        injectors: list[PluginId] = []
        for package in plan.plugins:
            for item in package.tree.injections:
                target = item.injection.target
                if (module == target or module.startswith(target + ".")) and (
                    package.manifest.plugin_id not in injectors
                ):
                    injectors.append(package.manifest.plugin_id)
        self.container.blame = ImportBlamed(
            module, tuple(injectors), type(error).__name__, None, _summary(error)
        )
        return self

    def materialize(self) -> Output:
        if self.container.blame is not None:
            return self.container.blame
        if self.container.error is not None or self.container.imported is None:
            raise RuntimeError("eager import is incomplete")
        return Imported(self.container.imported)
