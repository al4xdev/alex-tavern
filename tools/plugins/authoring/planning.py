"""Admit a plugin, resolve its requirements, order and plan them against a core tree.

This is the boot's planning path without pointers or a process: ordering and the planner
are the platform's own (`loaded_modules=frozenset()`, a pure projection), so exclusions
carry the same kinds and messages the runtime would journal.
"""

import ast
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.contracts import Exclusion, PluginId
from backend_logic.plugins.inject.contracts import InjectionPlan
from backend_logic.plugins.inject.plan.contracts import Input as PlanInput
from backend_logic.plugins.inject.plan.run import run as plan
from backend_logic.plugins.ordering.contracts import Candidate
from backend_logic.plugins.ordering.contracts import Input as OrderingInput
from backend_logic.plugins.ordering.run import run as order
from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import AdmittedPackage, WrapFile

from .resolve import Resolution, index_plugins, resolve


@dataclass(frozen=True)
class Prepared:
    """`ordered` is plan order (requirements first) after ordering exclusions."""

    package: AdmittedPackage
    resolution: Resolution
    ordering_excluded: Mapping[PluginId, Exclusion]
    ordered: tuple[AdmittedPackage, ...]
    plan: InjectionPlan

    def problems(self) -> tuple[str, ...]:
        """Every reason the plugin, or one of its requirements, would not load."""
        lines = [f"requirement: {problem}" for problem in self.resolution.problems]
        for excluded in (self.ordering_excluded, self.plan.excluded):
            for plugin_id, exclusion in sorted(excluded.items()):
                lines.append(f"excluded {plugin_id}: {exclusion.kind}: {exclusion.message}")
        return tuple(lines)


def prepare(plugin_dir: Path, *, core_root: Path, plugins_root: Path) -> Prepared:
    """Raise PackageError when the plugin itself fails admission; everything else is reported.

    Every candidate gets the same activation rank: without an Experience, ties between
    unrelated plugins fall back to plugin id, after requirements and order hints.
    """
    package = admit(plugin_dir.absolute())
    resolution = (
        resolve(package, index_plugins(plugins_root, exclude=package.root))
        if package.manifest.requires
        else Resolution(packages=(), problems=())
    )
    candidates = (*resolution.packages, package)
    ordering = order(
        OrderingInput(
            candidates=tuple(Candidate(manifest=item.manifest, rank=0) for item in candidates),
            disabled=frozenset(),
        )
    )
    by_id = {item.manifest.plugin_id: item for item in candidates}
    ordered = tuple(by_id[plugin_id] for plugin_id in ordering.ordered)
    injection = plan(
        PlanInput(core_root=core_root.absolute(), packages=ordered, loaded_modules=frozenset())
    )
    return Prepared(
        package=package,
        resolution=resolution,
        ordering_excluded=ordering.excluded,
        ordered=ordered,
        plan=injection,
    )


def _imports_wrapped_run(module: ast.Module, target: str) -> bool:
    for node in ast.walk(module):
        if isinstance(node, ast.Import):
            if any(alias.name == f"{target}.run" for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            names = {alias.name for alias in node.names}
            if node.level == 1 and (
                node.module == "run" or (node.module is None and "run" in names)
            ):
                return True
            if node.level == 0 and (
                node.module == f"{target}.run" or (node.module == target and "run" in names)
            ):
                return True
    return False


def lint_wrappers(package: AdmittedPackage) -> tuple[str, ...]:
    """Static wrap.py contract checks the boot would only discover while importing.

    A wrapper module loads as `P.run__wrap__<namespace>` while `P.run` is being bound, so it
    must define a plain `wrap` and must not import `P.run` (that is its own caller).
    """
    problems: list[str] = []
    for item in package.tree.injections:
        if not isinstance(item, WrapFile):
            continue
        path = package.root / item.wrap_file
        module = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        wraps = [
            node
            for node in module.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "wrap"
        ]
        if not wraps:
            problems.append(f"{item.wrap_file}: defines no top-level function wrap")
        elif isinstance(wraps[-1], ast.AsyncFunctionDef):
            problems.append(f"{item.wrap_file}: wrap must be a plain def that returns the run")
        if _imports_wrapped_run(module, item.injection.target):
            problems.append(
                f"{item.wrap_file}: imports {item.injection.target}.run; a wrapper receives "
                "it as original_run and is itself imported while that module is bound"
            )
    return tuple(problems)
