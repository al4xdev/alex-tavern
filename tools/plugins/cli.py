"""Plugins 2 authoring CLI (docs/design/plugin-authoring.md, plugins2.md section 7).

.venv/bin/python tools/plugins/cli.py <command> [options]

  scaffold --id ID --namespace NS --out DIR [--wrap TARGET]... [--add TARGET]... [--frontend]
  validate DIR        admission, wrap.py checks, requirements and targets against the core
  pack DIR --out FILE deterministic archive; prints its sha256 (the platform package digest)
  compile DIR --out WORKSPACE   core + requirements + plugin, as the runtime would inject
  check DIR           compile to a temporary workspace and run mypy (core configuration)
  test DIR            compile to a temporary workspace and run the plugin's tests/ there
  check-all           check and test every plugin directory under the plugins root
  trace DIR           the injection plan of the plugin and its requirements

`--core-root` (default: this repository) is the core tree plugins are planned against;
`--plugins-root` (default: <core-root>/plugins) is where `requires` entries are found.
Exit status: 0 success, 1 a check failed, 2 usage error.
"""

import argparse
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
# As a script only tools/plugins is importable; the platform packages live at the root.
if str(REPOSITORY) not in sys.path:
    sys.path.insert(0, str(REPOSITORY))

from authoring.gates import GateRun, run_mypy, run_pytest  # noqa: E402
from authoring.planning import Prepared, lint_wrappers, prepare  # noqa: E402
from authoring.resolve import plugin_directories  # noqa: E402
from authoring.scaffold import Request, ScaffoldError, scaffold  # noqa: E402
from authoring.signature import SignatureError  # noqa: E402
from authoring.trace import render_trace  # noqa: E402
from authoring.workspace import Compiled, CompileError, compile_workspace  # noqa: E402

from backend_logic.plugins.package.admit.run import run as admit  # noqa: E402
from backend_logic.plugins.package.contracts import PackageError  # noqa: E402
from backend_logic.plugins.package.pack.run import run as pack  # noqa: E402


class CliError(Exception):
    """An expected failure with a precise reason: printed as `error:` lines, exit status 1."""


@dataclass(frozen=True)
class Outcome:
    """Printed as is; `passed` False (a gate failed) exits with status 1."""

    lines: list[str]
    passed: bool


@dataclass(frozen=True)
class Roots:
    core: Path
    plugins: Path


def _roots(arguments: argparse.Namespace) -> Roots:
    core: Path = arguments.core_root
    plugins: Path | None = getattr(arguments, "plugins_root", None)
    core = core.absolute()
    return Roots(core=core, plugins=(plugins or core / "plugins").absolute())


def _prepare(directory: Path, roots: Roots) -> Prepared:
    try:
        return prepare(directory, core_root=roots.core, plugins_root=roots.plugins)
    except PackageError as error:
        raise CliError(f"{directory}: {error}") from None


def _origins(compiled: Compiled) -> list[str]:
    return [f"  {origin.path}  <- {origin.source}" for origin in compiled.origins]


def _compile(directory: Path, roots: Roots, workspace: Path) -> Compiled:
    prepared = _prepare(directory, roots)
    try:
        return compile_workspace(prepared, core_root=roots.core, workspace=workspace)
    except CompileError as error:
        raise CliError(str(error)) from None
    except FileExistsError as error:
        raise CliError(str(error)) from None


def _dependency_note(compiled: Compiled) -> list[str]:
    dependencies = [
        f"{package.manifest.plugin_id}: {', '.join(package.manifest.python_dependencies)}"
        for package in compiled.prepared.plan.plugins
        if package.manifest.python_dependencies
    ]
    if not dependencies:
        return []
    return [
        "note: python.dependencies are not installed by this tool; mypy and pytest use the "
        f"repository .venv ({'; '.join(dependencies)})"
    ]


def _gate_lines(run: GateRun) -> list[str]:
    if run.skipped is not None:
        return [f"{run.name}: skipped ({run.skipped})"]
    status = "passed" if run.passed else f"FAILED (exit {run.returncode})"
    output = run.output.rstrip()
    return [f"{run.name}: {status}", *([output] if output else [])]


def command_scaffold(arguments: argparse.Namespace, roots: Roots) -> Outcome:
    wraps: list[str] = arguments.wrap or []
    adds: list[str] = arguments.add or []
    request = Request(
        plugin_id=arguments.id,
        namespace=arguments.namespace,
        out=arguments.out,
        wraps=tuple(wraps),
        adds=tuple(adds),
        frontend=arguments.frontend,
    )
    ruff = REPOSITORY / ".venv" / "bin" / "ruff"
    try:
        result = scaffold(request, core_root=roots.core, ruff=ruff if ruff.is_file() else None)
    except (ScaffoldError, SignatureError) as error:
        raise CliError(str(error)) from None
    lines = [f"scaffolded {request.plugin_id} at {result.root}"]
    lines += [f"  {path}" for path in result.files]
    if result.formatter is None:
        lines.append(f"note: {ruff} not found; generated Python is not ruff-formatted")
    cli = Path(sys.argv[0])
    lines += [
        "next:",
        f"  {cli} validate {result.root}",
        f"  {cli} compile {result.root} --out <workspace>   # open it in VS Code",
        f"  {cli} check {result.root} && {cli} test {result.root}",
    ]
    return Outcome(lines, passed=True)


def command_validate(arguments: argparse.Namespace, roots: Roots) -> Outcome:
    directory: Path = arguments.directory
    prepared = _prepare(directory, roots)
    manifest = prepared.package.manifest
    problems = (*lint_wrappers(prepared.package), *prepared.problems())
    if problems:
        raise CliError("\n".join(problems))
    lines = [
        f"valid: {manifest.plugin_id} {manifest.version} [{manifest.namespace}] "
        f"({len(prepared.package.tree.files)} files)",
        f"core: {roots.core}",
    ]
    for package in prepared.resolution.packages:
        lines.append(
            f"requires {package.manifest.plugin_id} {package.manifest.version} at {package.root}"
        )
    for injection in manifest.injections:
        lines.append(f"{injection.mode} {injection.target}")
    return Outcome(lines, passed=True)


def command_pack(arguments: argparse.Namespace, roots: Roots) -> Outcome:
    directory: Path = arguments.directory
    out: Path = arguments.out
    try:
        package = admit(directory.absolute())
    except PackageError as error:
        raise CliError(f"{directory}: {error}") from None
    if out.absolute().is_relative_to(package.root):
        raise CliError(f"{out}: the archive cannot be written inside the package it packs")
    packed = pack(package)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(packed.archive)
    return Outcome([f"{packed.sha256}  {out}"], passed=True)


def command_compile(arguments: argparse.Namespace, roots: Roots) -> Outcome:
    directory: Path = arguments.directory
    out: Path = arguments.out
    compiled = _compile(directory, roots, out)
    order = ", ".join(
        f"{package.manifest.plugin_id} {package.manifest.version}"
        for package in compiled.prepared.plan.plugins
    )
    lines = [
        f"compiled into {compiled.root}",
        f"plan order: {order}",
        "workspace files that differ from the core:",
        *_origins(compiled),
        *_dependency_note(compiled),
    ]
    return Outcome(lines, passed=True)


def _outside_plan(compiled: Compiled, output: str) -> list[str]:
    """mypy error locations in files the plan did not write (core files, copied as is).

    Such errors are either the core's own (it does not type-check without the plugin) or a
    consumer broken by a wrapped/overridden type; running mypy on the core tells them apart.
    """
    written = [origin.path for origin in compiled.origins]
    outside: list[str] = []
    for line in output.splitlines():
        path, separator, rest = line.partition(":")
        if not separator or ": error:" not in rest:
            continue
        inside = any(
            path == item or (item.endswith("/") and path.startswith(item)) for item in written
        )
        if not inside:
            outside.append(path)
    return outside


def _check(
    directory: Path, roots: Roots, *, mypy: bool, pytest: bool, cache: Path | None
) -> Outcome:
    """`cache`: a mypy cache shared by serial checks; None for one private to this check."""
    with tempfile.TemporaryDirectory(prefix="plugin-workspace-") as temporary:
        compiled = _compile(directory, roots, Path(temporary) / "workspace")
        lines = _dependency_note(compiled)
        passed = True
        if mypy:
            cache_dir = cache or Path(temporary) / "mypy-cache"
            run = run_mypy(REPOSITORY, compiled.root, cache_dir=cache_dir)
            lines += _gate_lines(run)
            passed = passed and run.passed
            outside = _outside_plan(compiled, run.output)
            if outside:
                lines.append(
                    f"note: {len(outside)} of these errors are in core files the plan does not "
                    f"change ({', '.join(sorted(set(outside)))}): if the core alone fails "
                    "`.venv/bin/mypy backend_logic backend_frontend`, they are not this plugin's"
                )
        if pytest:
            run = run_pytest(REPOSITORY, compiled.root)
            lines += _gate_lines(run)
            passed = passed and run.passed
        if not passed:
            lines.append("workspace paths (this workspace is temporary; `compile` keeps one):")
            lines += _origins(compiled)
    return Outcome(lines, passed)


def command_check(arguments: argparse.Namespace, roots: Roots) -> Outcome:
    return _check(arguments.directory, roots, mypy=True, pytest=False, cache=None)


def command_test(arguments: argparse.Namespace, roots: Roots) -> Outcome:
    return _check(arguments.directory, roots, mypy=False, pytest=True, cache=None)


def command_check_all(arguments: argparse.Namespace, roots: Roots) -> Outcome:
    explicit: Path | None = arguments.plugins_root
    if explicit is not None and not explicit.is_dir():
        raise CliError(f"{explicit} is not a directory")
    directories = plugin_directories(roots.plugins)
    lines = [f"check-all: {len(directories)} plugin directories under {roots.plugins}"]
    summary: list[str] = []
    failed = 0
    # Workspaces share almost every module; mypy revalidates cached ones by content hash.
    with tempfile.TemporaryDirectory(prefix="plugin-mypy-cache-") as cache:
        for directory in directories:
            lines.append(f"== {directory.name}/")
            try:
                outcome = _check(directory, roots, mypy=True, pytest=True, cache=Path(cache))
            except CliError as error:
                outcome = Outcome([f"error: {line}" for line in str(error).splitlines()], False)
            lines += outcome.lines
            failed += 0 if outcome.passed else 1
            summary.append(f"  {'ok    ' if outcome.passed else 'FAILED'}  {directory.name}/")
    lines += ["summary:", *summary, f"{len(directories) - failed} passed, {failed} failed"]
    return Outcome(lines, passed=not failed)


def command_trace(arguments: argparse.Namespace, roots: Roots) -> Outcome:
    return Outcome(render_trace(_prepare(arguments.directory, roots)), passed=True)


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--core-root", type=Path, default=REPOSITORY)
    search = argparse.ArgumentParser(add_help=False)
    search.add_argument("--plugins-root", type=Path, default=None)

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    scaffold_parser = commands.add_parser("scaffold", parents=[common])
    scaffold_parser.add_argument("--id", required=True)
    scaffold_parser.add_argument("--namespace", required=True)
    scaffold_parser.add_argument("--out", type=Path, required=True)
    scaffold_parser.add_argument("--wrap", action="append", metavar="TARGET")
    scaffold_parser.add_argument("--add", action="append", metavar="TARGET")
    scaffold_parser.add_argument("--frontend", action="store_true")
    for name in ("validate", "check", "test", "trace"):
        commands.add_parser(name, parents=[common, search]).add_argument("directory", type=Path)
    pack_parser = commands.add_parser("pack", parents=[common])
    pack_parser.add_argument("directory", type=Path)
    pack_parser.add_argument("--out", type=Path, required=True)
    compile_parser = commands.add_parser("compile", parents=[common, search])
    compile_parser.add_argument("directory", type=Path)
    compile_parser.add_argument("--out", type=Path, required=True)
    commands.add_parser("check-all", parents=[common, search])
    return parser


_COMMANDS = {
    "scaffold": command_scaffold,
    "validate": command_validate,
    "pack": command_pack,
    "compile": command_compile,
    "check": command_check,
    "test": command_test,
    "check-all": command_check_all,
    "trace": command_trace,
}


def main(argv: Sequence[str]) -> int:
    arguments = _parser().parse_args(argv)
    command: str = arguments.command
    try:
        outcome = _COMMANDS[command](arguments, _roots(arguments))
    except CliError as error:
        print("\n".join(f"error: {line}" for line in str(error).splitlines()))
        return 1
    print("\n".join(outcome.lines))
    return 0 if outcome.passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
