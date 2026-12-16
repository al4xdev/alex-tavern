"""`scaffold` against the real core: the package validates, type-checks and tests as generated.

The wrappers are derived from the real core runs of a sync seam (Director context), an async
seam (input transform) and a contextlib-decorated one (the application resource run), so
the signature reader is exercised on each run style the core has.
"""

import ast
import subprocess
from pathlib import Path

from test_plugin_cli_fakes import CONTEXT, RUFF, TRANSFORM, cli
from test_plugins2_fakes import REPOSITORY, run_python

APPLICATION = "backend_logic.runtime.application"


def _scaffold(out: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return cli(
        "scaffold",
        "--id",
        "dev.cli-test.fresh",
        "--namespace",
        "fresh",
        "--out",
        out,
        "--wrap",
        CONTEXT,
        "--wrap",
        TRANSFORM,
        "--wrap",
        APPLICATION,
        "--add",
        "backend_logic.extensions.fresh",
        *extra,
    )


def test_scaffold_validates_checks_and_tests_out_of_the_box(tmp_path: Path) -> None:
    plugin = tmp_path / "fresh"
    scaffolded = _scaffold(plugin, "--frontend")
    assert scaffolded.returncode == 0, scaffolded.stdout
    written = sorted(str(path.relative_to(plugin)) for path in plugin.rglob("*") if path.is_file())
    assert written == [
        "backend_logic/extensions/fresh/__init__.py",
        "backend_logic/roles/director/beat/context/wrap.py",
        "backend_logic/runtime/application/wrap.py",
        "backend_logic/sessions/turn/input/transform/wrap.py",
        "frontend/index.js",
        "plugin.json",
        "tests/test_fresh.py",
    ]
    assert "export function activate(sdk)" in (plugin / "frontend/index.js").read_text()

    validated = cli("validate", plugin)
    assert validated.returncode == 0, validated.stdout
    assert validated.stdout.startswith("valid: dev.cli-test.fresh 0.1.0 [fresh]")

    checked = cli("check", plugin)
    assert checked.returncode == 0, checked.stdout
    assert "mypy: passed" in checked.stdout

    tested = cli("test", plugin)
    assert tested.returncode == 0, tested.stdout
    assert "4 passed" in tested.stdout

    # The repository lint gate covers plugins/, so generated code must already satisfy it.
    for command in (["check"], ["format", "--check"]):
        linted = subprocess.run(
            [str(RUFF), *command, "--no-cache", "--config", str(REPOSITORY / "pyproject.toml")]
            + [str(plugin)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert linted.returncode == 0, linted.stdout


def _function(path: Path, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    module = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(module):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name:
            return node
    raise AssertionError(f"{path} defines no {name}")


def _shape(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
    """Kind, name, annotation and default of each parameter; return; async; decorators."""
    arguments = node.args
    padded = [None] * (len(arguments.posonlyargs) + len(arguments.args) - len(arguments.defaults))
    defaults: list[ast.expr | None] = [*padded, *arguments.defaults]
    described = [
        ("positional", item, default)
        for item, default in zip([*arguments.posonlyargs, *arguments.args], defaults, strict=True)
    ] + [
        ("keyword", item, default)
        for item, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)
    ]
    shape = [
        f"{kind} {item.arg}: {ast.unparse(item.annotation) if item.annotation else '?'}"
        f" = {ast.unparse(default) if default else '-'}"
        for kind, item, default in described
    ]
    returns = ast.unparse(node.returns) if node.returns else "?"
    decorators = ",".join(ast.unparse(item) for item in node.decorator_list)
    return (*shape, f"-> {returns}", type(node).__name__, decorators)


def test_scaffolded_wrappers_keep_the_exact_core_signature(tmp_path: Path) -> None:
    plugin = tmp_path / "fresh"
    assert _scaffold(plugin).returncode == 0
    for target in (CONTEXT, TRANSFORM, APPLICATION):
        relative = Path(*target.split("."))
        core = _function(REPOSITORY / relative / "run.py", "run")
        wrapper = _function(plugin / relative / "wrap.py", "run")
        assert _shape(wrapper) == _shape(core), target
        protocol = _function(plugin / relative / "wrap.py", "__call__")
        assert [item.arg for item in protocol.args.args] == [
            "self",
            *(item.arg for item in core.args.args),
        ]
        assert [item.arg for item in protocol.args.kwonlyargs] == [
            item.arg for item in core.args.kwonlyargs
        ]


_RUNTIME = """
    import asyncio
    import sys
    from pathlib import Path

    from backend_logic.plugins.inject.finder.run import run as install
    from backend_logic.plugins.inject.plan.contracts import Input
    from backend_logic.plugins.inject.plan.run import run as plan
    from backend_logic.plugins.package.admit.run import run as admit


    class Events:
        def event(self, plugin_id, name, details):
            print("event", plugin_id, name, dict(details))


    package = admit(Path(sys.argv[1]))
    planned = plan(Input(Path(sys.argv[2]), (package,), frozenset(sys.modules)))
    assert not planned.excluded, planned.excluded
    install(planned, events=Events())

    from backend_logic.extensions import fresh
    from backend_logic.roles.director.beat.context import run as context
    from backend_logic.runtime.application import run as application
    from backend_logic.sessions.turn.input.contracts import InputTexts
    from backend_logic.sessions.turn.input.transform import run as transform

    print(fresh.__name__)
    print(context.run.__module__)
    print(transform.run.__module__)
    print(application.run.__module__)
    print(asyncio.run(transform.run(InputTexts("hi", "", "", ""))).speech)
"""


def test_scaffold_loads_under_the_runtime_finder(tmp_path: Path) -> None:
    """Same package, other projection: the boot's finder composes and signature-checks it."""
    plugin = tmp_path / "fresh"
    assert _scaffold(plugin).returncode == 0
    lines = run_python(
        _RUNTIME, path_root=REPOSITORY, arguments=[str(plugin), str(REPOSITORY)]
    ).splitlines()
    assert lines == [
        "backend_logic.extensions.fresh",
        f"{CONTEXT}.run__wrap__fresh",
        f"{TRANSFORM}.run__wrap__fresh",
        f"{APPLICATION}.run__wrap__fresh",
        "hi",
    ]


def test_scaffold_refuses_what_it_cannot_derive_and_writes_nothing(tmp_path: Path) -> None:
    cases = {
        "local-default": (
            ["--wrap", "backend_logic.sessions.publish"],
            "uses _silent, defined in run.py itself",
        ),
        "missing-run": (
            ["--wrap", "backend_logic.no_such_package"],
            "the core has no backend_logic/no_such_package/run.py",
        ),
        "existing-add": (
            ["--add", "backend_logic.roles"],
            "cannot add backend_logic.roles: it already exists",
        ),
        "boot-closure": (
            ["--wrap", "backend_logic.plugins.space"],
            "inside the plugin platform's boot closure",
        ),
    }
    for name, (options, reason) in cases.items():
        out = tmp_path / name
        refused = cli(
            "scaffold", "--id", "dev.cli-test.x", "--namespace", "x", "--out", out, *options
        )
        assert refused.returncode == 1, (name, refused.stdout)
        assert reason in refused.stdout, (name, refused.stdout)
        assert not out.exists(), name

    bad_namespace = cli(
        "scaffold", "--id", "dev.cli-test.x", "--namespace", "Bad-NS", "--out", tmp_path / "ns"
    )
    assert bad_namespace.returncode == 1
    assert "error: plugin.json namespace: invalid namespace 'Bad-NS'" in bad_namespace.stdout

    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "keep.txt").write_text("mine", encoding="utf-8")
    refused = cli("scaffold", "--id", "dev.cli-test.x", "--namespace", "x", "--out", occupied)
    assert refused.returncode == 1
    assert "exists and is not an empty directory" in refused.stdout
    assert [path.name for path in occupied.iterdir()] == ["keep.txt"]
