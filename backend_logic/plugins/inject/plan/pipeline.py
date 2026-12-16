import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from backend_logic.plugins.contracts import Exclusion, PluginId
from backend_logic.plugins.inject.contracts import (
    InjectionPlan,
    OverrideLayer,
    PlannedAdd,
    PlannedOverride,
    PlannedWrap,
    WrapLayer,
)
from backend_logic.plugins.package.contracts import (
    AddFiles,
    AdmittedPackage,
    ModuleName,
    Namespace,
    OverrideFiles,
    WrapFile,
)

from .container import Container
from .contracts import Input


@dataclass(frozen=True)
class _Location:
    """Directory of an existing package in the merged view; `provider` None means core."""

    directory: Path
    provider: PluginId | None


def _defines_run(path: Path) -> bool:
    try:
        module = ast.parse(path.read_bytes().decode("utf-8"), filename=str(path))
    except OSError, SyntaxError, ValueError:
        return False
    return any(
        isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "run"
        for node in module.body
    )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        if not initial.core_root.is_absolute():
            raise ValueError("core root must be absolute")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("planning requires input")
        return self.container.input

    def _locate(self, target: ModuleName) -> _Location | None:
        """Find a package in core, or in a package an accepted plugin added."""
        core_directory = self._input().core_root.joinpath(*target.split("."))
        if (core_directory / "__init__.py").is_file():
            return _Location(core_directory, None)
        for added in self.container.adds.values():
            if target == added.target:
                return _Location(added.directory, added.plugin_id)
            if target.startswith(added.target + "."):
                rest = target.removeprefix(added.target + ".").split(".")
                directory = added.directory.joinpath(*rest)
                if (directory / "__init__.py").is_file():
                    return _Location(directory, added.plugin_id)
        return None

    def _exists(self, target: ModuleName) -> bool:
        """Whether `target` is a module or directory in core or inside an added package."""
        directory = self._input().core_root
        parts = target.split(".")
        # Inside an added package nothing exists in core, so only the plugin tree matters.
        for added in self.container.adds.values():
            if target.startswith(added.target + "."):
                directory = added.directory
                parts = target.removeprefix(added.target + ".").split(".")
                break
        return (
            directory.joinpath(*parts).exists()
            or directory.joinpath(*parts[:-1], parts[-1] + ".py").exists()
        )

    def _check_add(self, item: AddFiles, closure: frozenset[PluginId]) -> Exclusion | None:
        target = item.injection.target
        if target in self._input().loaded_modules:
            return Exclusion("already_imported", f"{target} was imported before injection")
        rival = self.container.adds.get(target)
        if rival is not None:
            return Exclusion("conflict", f"cannot add {target}: {rival.plugin_id} already adds it")
        if self._exists(target):
            return Exclusion("invalid_target", f"cannot add {target}: it already exists")
        parent = self._locate(ModuleName(target.rsplit(".", 1)[0]))
        if parent is None:
            return Exclusion(
                "invalid_target", f"cannot add {target}: its parent package is missing"
            )
        if parent.provider is not None and parent.provider not in closure:
            return Exclusion(
                "invalid_target",
                f"cannot add {target}: its parent is added by {parent.provider}, "
                "which this plugin does not require",
            )
        return None

    def _check_override(
        self, plugin_id: PluginId, item: OverrideFiles, closure: frozenset[PluginId]
    ) -> Exclusion | None:
        target = item.injection.target
        loaded = self._input().loaded_modules
        # Only the overridden modules are intercepted; `target` itself may already be loaded.
        imported = [
            name for name in (f"{target}.{module}" for module in item.modules) if name in loaded
        ]
        if imported:
            return Exclusion("already_imported", f"{imported[0]} was imported before injection")
        location = self._locate(target)
        if location is None:
            return Exclusion("invalid_target", f"cannot override {target}: package is missing")
        if location.provider is not None and location.provider not in closure:
            return Exclusion(
                "invalid_target",
                f"cannot override {target}: it is added by {location.provider}, "
                "which this plugin does not require",
            )
        for module in item.modules:
            if not (location.directory / f"{module}.py").is_file():
                return Exclusion(
                    "invalid_target", f"cannot override {target}.{module}: module is missing"
                )
        for layer in self.container.overrides.get(target, []):
            shared = sorted(set(layer.modules) & set(item.modules))
            if shared and layer.plugin_id not in closure:
                return Exclusion(
                    "conflict",
                    f"{layer.plugin_id} also overrides {target}.{shared[0]} "
                    f"and {plugin_id} does not require it",
                )
        return None

    def _check_wrap(
        self, item: WrapFile, namespace: Namespace, closure: frozenset[PluginId]
    ) -> Exclusion | None:
        target = item.injection.target
        if f"{target}.run" in self._input().loaded_modules:
            return Exclusion("already_imported", f"{target}.run was imported before injection")
        location = self._locate(target)
        if location is None:
            return Exclusion("invalid_target", f"cannot wrap {target}.run: package is missing")
        if location.provider is not None and location.provider not in closure:
            return Exclusion(
                "invalid_target",
                f"cannot wrap {target}.run: {target} is added by {location.provider}, "
                "which this plugin does not require",
            )
        base_run = location.directory / "run.py"
        replaced = any("run" in layer.modules for layer in self.container.overrides.get(target, []))
        if not base_run.is_file() or (not replaced and not _defines_run(base_run)):
            return Exclusion("invalid_target", f"cannot wrap {target}.run: it does not define run")
        # The projection writes these names into `P/`; a module already using one would be lost.
        for generated in ("run__core", f"run__wrap__{namespace}"):
            if (location.directory / f"{generated}.py").exists() or (
                location.directory / generated
            ).exists():
                return Exclusion(
                    "invalid_target",
                    f"cannot wrap {target}.run: {target}.{generated} already exists",
                )
        return None

    def _check(self, package: AdmittedPackage) -> Exclusion | None:
        manifest = package.manifest
        closure: set[PluginId] = set()
        for requirement in manifest.requires:
            required = self.container.closures.get(requirement.plugin_id)
            if required is None:
                return Exclusion(
                    "excluded_requirement",
                    f"requires {requirement.plugin_id}, which is disabled for this boot",
                )
            closure |= required | {requirement.plugin_id}
        owner = self.container.namespaces.get(manifest.namespace)
        if owner is not None:
            return Exclusion(
                "duplicate_namespace",
                f"namespace {manifest.namespace!r} is already used by {owner}",
            )
        frozen = frozenset(closure)
        for item in package.tree.injections:
            if isinstance(item, AddFiles):
                exclusion = self._check_add(item, frozen)
            elif isinstance(item, OverrideFiles):
                exclusion = self._check_override(manifest.plugin_id, item, frozen)
            else:
                exclusion = self._check_wrap(item, manifest.namespace, frozen)
            if exclusion is not None:
                return exclusion
        self.container.closures[manifest.plugin_id] = frozen
        return None

    def _accept(self, package: AdmittedPackage) -> None:
        manifest = package.manifest
        self.container.accepted.append(package)
        self.container.namespaces[manifest.namespace] = manifest.plugin_id
        for item in package.tree.injections:
            target = item.injection.target
            if isinstance(item, AddFiles):
                self.container.adds[target] = PlannedAdd(
                    target, manifest.plugin_id, package.root / item.directory
                )
            elif isinstance(item, OverrideFiles):
                self.container.overrides.setdefault(target, []).append(
                    OverrideLayer(manifest.plugin_id, package.root / item.directory, item.modules)
                )
            else:
                self.container.wraps.setdefault(target, []).append(
                    WrapLayer(
                        manifest.plugin_id,
                        manifest.namespace,
                        package.root / item.wrap_file,
                        item.injection.on_error,
                    )
                )

    def plan_plugins(self) -> Self:
        """Single pass in plan order: requirements always precede their dependents.

        On a conflict the plugin that arrives later in plan order is the one excluded, so
        activation order decides deterministically which of two rivals loads.
        """
        for package in self._input().packages:
            exclusion = self._check(package)
            if exclusion is not None:
                self.container.excluded[package.manifest.plugin_id] = exclusion
                continue
            self._accept(package)
        self.container.planned = True
        return self

    def materialize(self) -> InjectionPlan:
        if not self.container.planned:
            raise RuntimeError("planning is incomplete")
        return InjectionPlan(
            core_root=self._input().core_root,
            plugins=tuple(self.container.accepted),
            adds=tuple(self.container.adds.values()),
            overrides=tuple(
                PlannedOverride(target, tuple(layers))
                for target, layers in self.container.overrides.items()
            ),
            wraps=tuple(
                PlannedWrap(target, tuple(layers))
                for target, layers in self.container.wraps.items()
            ),
            excluded=dict(self.container.excluded),
        )
