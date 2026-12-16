"""Project a prepared plan into a workspace directory that mypy, pytest and VS Code can open.

The platform projection writes the merged applications; this adds what makes the directory
a self-contained project: the core `pyproject.toml` (mypy and pytest configuration), the
core test isolation `conftest.py` at the workspace root (temporary data root, no network)
and the plugin's own `tests/` as the workspace `tests/`.
"""

import shutil
from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.project.contracts import Input as ProjectInput
from backend_logic.plugins.project.run import run as project

from .planning import Prepared


@dataclass(frozen=True)
class Origin:
    """A workspace path (relative) and where its content comes from."""

    path: str
    source: str


@dataclass(frozen=True)
class Compiled:
    root: Path
    prepared: Prepared
    origins: tuple[Origin, ...]


class CompileError(ValueError):
    """The plugin set cannot be projected; the message lists every reason."""


def _relative(root: Path, path: Path) -> str:
    return str(path.relative_to(root))


def origins(prepared: Prepared, root: Path) -> tuple[Origin, ...]:
    """Every generated, added or overridden path of the plan, mapped back to its source."""
    plan = prepared.plan
    found: list[Origin] = []
    for wrap in sorted(plan.wraps, key=lambda item: item.target):
        directory = root.joinpath(*wrap.target.split("."))
        layers = " <- ".join(
            f"{layer.module_basename} ({layer.plugin_id})" for layer in wrap.layers
        )
        found.append(
            Origin(_relative(root, directory / "run.py"), f"generated: run__core <- {layers}")
        )
        found.append(Origin(_relative(root, directory / "run__core.py"), "the run.py it wraps"))
        found.extend(
            Origin(_relative(root, directory / f"{layer.module_basename}.py"), str(layer.wrap_file))
            for layer in wrap.layers
        )
    for add in sorted(plan.adds, key=lambda item: item.target):
        directory = root.joinpath(*add.target.split("."))
        found.append(Origin(_relative(root, directory) + "/", f"{add.directory} ({add.plugin_id})"))
    for override in sorted(plan.overrides, key=lambda item: item.target):
        directory = root.joinpath(*override.target.split("."))
        for module, source in sorted(override.winners().items()):
            found.append(Origin(_relative(root, directory / f"{module}.py"), str(source)))
    return tuple(found)


def compile_workspace(prepared: Prepared, *, core_root: Path, workspace: Path) -> Compiled:
    """Refuse any requirement problem or exclusion: a partial plugin set is not the plugin."""
    problems = prepared.problems()
    if problems:
        raise CompileError("\n".join(problems))
    root = project(ProjectInput(plan=prepared.plan, workspace=workspace.absolute())).root
    copied: list[Origin] = []
    pyproject = core_root / "pyproject.toml"
    if pyproject.is_file():
        shutil.copyfile(pyproject, root / "pyproject.toml")
        copied.append(Origin("pyproject.toml", str(pyproject)))
    conftest = core_root / "tests" / "conftest.py"
    if conftest.is_file():
        shutil.copyfile(conftest, root / "conftest.py")
        copied.append(Origin("conftest.py", str(conftest)))
    tests = prepared.package.root / "tests"
    if tests.is_dir():
        shutil.copytree(
            tests, root / "tests", ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )
        copied.append(Origin("tests/", str(tests)))
    return Compiled(root=root, prepared=prepared, origins=(*origins(prepared, root), *copied))
