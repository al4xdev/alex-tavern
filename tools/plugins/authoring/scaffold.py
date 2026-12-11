"""Write a new schema-v2 plugin package that validates and type-checks as generated.

Files are generated into a staging directory, formatted with the repository's ruff, then
admitted and planned against the core; only a package that passes is copied to `out`.
"""

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from backend_logic.plugins.package.contracts import PackageError
from backend_logic.plugins.package.manifest.run import run as decode_manifest
from backend_logic.storage.files import JsonValue

from .planning import lint_wrappers, prepare
from .signature import CoreRun, read_core_run, render_wrap


class ScaffoldError(ValueError):
    pass


@dataclass(frozen=True)
class Request:
    plugin_id: str
    namespace: str
    out: Path
    wraps: tuple[str, ...]
    adds: tuple[str, ...]
    frontend: bool


@dataclass(frozen=True)
class Scaffolded:
    """`formatter` is the ruff that formatted the Python files, None when none was found."""

    root: Path
    files: tuple[PurePosixPath, ...]
    formatter: Path | None


def _manifest(request: Request) -> dict[str, JsonValue]:
    injections: list[JsonValue] = [{"target": target, "mode": "add"} for target in request.adds]
    injections += [
        {"target": target, "mode": "wrap", "on_error": "abort"} for target in request.wraps
    ]
    document: dict[str, JsonValue] = {
        "schema_version": 2,
        "id": request.plugin_id,
        "namespace": request.namespace,
        "name": request.plugin_id,
        "description": "",
        "license": "UNLICENSED",
        "version": "0.1.0",
        "authors": ["Plugin author"],
        "requires": [],
        "permissions": [],
        "injections": injections,
    }
    if request.frontend:
        document["frontend"] = {"entry": "frontend/index.js"}
    return document


def _directory(target: str) -> PurePosixPath:
    return PurePosixPath(*target.split("."))


def _aliases(targets: tuple[str, ...]) -> dict[str, str]:
    """Module alias per target: its shortest last-segments suffix unique among `targets`."""

    def suffix(target: str, size: int) -> str:
        return "_".join(target.split(".")[1:][-size:]) + "_run"

    aliases: dict[str, str] = {}
    for target in targets:
        size = 1
        while size < len(target.split(".")) - 1 and any(
            suffix(other, size) == suffix(target, size) for other in targets if other != target
        ):
            size += 1
        aliases[target] = suffix(target, size)
    return aliases


def _tests(request: Request, runs: tuple[CoreRun, ...]) -> str:
    """Smoke tests that hold in the compiled workspace and at runtime alike.

    In both, `P.run.run` is the composition whose outermost layer is this plugin's wrapper
    (requirements are inner), so the bound function comes from `P.run__wrap__<namespace>`.
    """
    aliases = _aliases(tuple(run.target for run in runs))
    imports: list[str] = []
    tests: list[str] = []
    if any(run.style == "async" for run in runs):
        imports.append("import inspect")
    for run in runs:
        alias = aliases[run.target]
        package, _, leaf = run.target.rpartition(".")
        imports.append(f"from {package}.{leaf} import run as {alias}")
        tests += [
            "",
            "",
            f"def test_{alias}_is_wrapped_by_this_plugin() -> None:",
            f'    wrapper = "{run.target}.run__wrap__{request.namespace}"',
            f"    assert {alias}.run.__module__ == wrapper",
        ]
        if run.style == "async":
            tests.append(f"    assert inspect.iscoroutinefunction({alias}.run)")
    for target in request.adds:
        package, _, leaf = target.rpartition(".")
        alias = f"{leaf}_package"
        imports.append(f"from {package} import {leaf} as {alias}")
        tests += [
            "",
            "",
            f"def test_{leaf}_package_is_added() -> None:",
            f'    assert {alias}.__name__ == "{target}"',
        ]
    header = [
        f'"""Tests of {request.plugin_id}, run in its compiled workspace.',
        "",
        "`tools/plugins/cli.py test` copies this directory to the workspace `tests/` and runs",
        "pytest there: imports resolve to the core with this plugin and its requirements",
        "injected. Exercise each wrapper with a typed input of its seam next to these checks.",
        '"""',
        "",
    ]
    return "\n".join([*header, *imports, *tests, ""])


_FRONTEND = """\
// {plugin_id} frontend entry. The plugin runtime imports this module and calls
// activate(sdk) once; see docs/design/plugin-authoring.md for the SDK surface.
export function activate(sdk) {{
    void sdk;
}}
"""


def _format(staging: Path, files: list[Path], *, core_root: Path, ruff: Path | None) -> None:
    """Sort imports and format with the core ruff configuration, as the lint gate will."""
    if ruff is None or not files:
        return
    config = core_root / "pyproject.toml"
    options = ["--config", str(config)] if config.is_file() else []
    for command in (["check", "--fix", "--select", "I"], ["format"]):
        completed = subprocess.run(
            [str(ruff), *command, "--quiet", "--no-cache", *options, *map(str, files)],
            cwd=staging,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            raise ScaffoldError(f"ruff {command[0]} failed:\n{completed.stdout}{completed.stderr}")


def scaffold(request: Request, *, core_root: Path, ruff: Path | None) -> Scaffolded:
    out = request.out.absolute()
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ScaffoldError(f"{out} exists and is not an empty directory")
    document = _manifest(request)
    try:
        decode_manifest(document)
    except PackageError as error:
        raise ScaffoldError(str(error)) from None
    runs = tuple(read_core_run(core_root, target) for target in request.wraps)

    files: dict[PurePosixPath, str] = {
        PurePosixPath("plugin.json"): json.dumps(document, indent=2) + "\n"
    }
    for target in request.adds:
        files[_directory(target) / "__init__.py"] = (
            f'"""Plugin-owned package added by {request.plugin_id}."""\n'
        )
    for run in runs:
        files[_directory(run.target) / "wrap.py"] = render_wrap(run, plugin_id=request.plugin_id)
    if runs or request.adds:
        files[PurePosixPath("tests") / f"test_{request.namespace}.py"] = _tests(request, runs)
    if request.frontend:
        files[PurePosixPath("frontend/index.js")] = _FRONTEND.format(plugin_id=request.plugin_id)

    with tempfile.TemporaryDirectory(prefix="plugin-scaffold-") as temporary:
        staging = Path(temporary) / "package"
        for relative, text in files.items():
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        python = [staging / relative for relative in files if relative.suffix == ".py"]
        _format(staging, python, core_root=core_root, ruff=ruff)
        try:
            # A new package requires nothing, so no plugins root is searched.
            prepared = prepare(staging, core_root=core_root, plugins_root=core_root / "plugins")
        except PackageError as error:
            raise ScaffoldError(f"the generated package fails admission: {error}") from None
        problems = (*prepared.problems(), *lint_wrappers(prepared.package))
        if problems:
            raise ScaffoldError("\n".join(problems))
        out.mkdir(parents=True, exist_ok=True)
        shutil.copytree(staging, out, dirs_exist_ok=True)
    return Scaffolded(root=out, files=tuple(sorted(files)), formatter=ruff)
