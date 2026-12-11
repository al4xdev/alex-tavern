"""`validate`, `check` and `test` fail for the plugin's own faults, each with a located reason."""

from pathlib import Path

from test_plugin_cli_fakes import CONTEXT, TRANSFORM, cli, speech_test, wrong_plugin
from test_plugins2_fakes import FixturePlugin

_IDENTITY_TRANSFORM = """
from typing import Protocol

from ..contracts import InputTexts


class Run(Protocol):
    async def __call__(self, initial: InputTexts) -> InputTexts: ...


def wrap(original_run: Run) -> Run:
    async def run(initial: InputTexts) -> InputTexts:
        return await original_run(initial)

    return run
"""


def test_check_reports_a_wrong_wrapper_type_at_the_generated_run(tmp_path: Path) -> None:
    plugin = wrong_plugin().write(tmp_path / "wrong")
    # Admission and planning cannot see types: the package is valid.
    assert cli("validate", plugin).returncode == 0

    checked = cli("check", plugin)
    assert checked.returncode == 1, checked.stdout
    generated = Path(*CONTEXT.split(".")) / "run.py"
    errors = [line for line in checked.stdout.splitlines() if ": error:" in line]
    # The composition applies `wrap` to the real core run there, so mypy reports it there.
    assert any(line.startswith(f"{generated}:") and "[arg-type]" in line for line in errors)
    assert f"  {generated}  <- generated: run__core <- run__wrap__wrong" in checked.stdout
    wrap_source = plugin / Path(*CONTEXT.split(".")) / "wrap.py"
    assert f"run__wrap__wrong.py  <- {wrap_source}" in checked.stdout


def test_test_command_runs_plugin_tests_in_the_workspace_and_fails_with_them(
    tmp_path: Path,
) -> None:
    passing = FixturePlugin(
        plugin_id="dev.cli-test.identity",
        namespace="identity",
        version="0.1.0",
        injections=[{"target": TRANSFORM, "mode": "wrap"}],
        files={
            "backend_logic/sessions/turn/input/transform/wrap.py": _IDENTITY_TRANSFORM,
            "tests/test_identity.py": speech_test("hi"),
        },
    ).write(tmp_path / "identity")
    tested = cli("test", passing)
    assert tested.returncode == 0, tested.stdout
    assert "1 passed" in tested.stdout

    failing = FixturePlugin(
        plugin_id="dev.cli-test.identity",
        namespace="identity",
        version="0.1.0",
        injections=[{"target": TRANSFORM, "mode": "wrap"}],
        files={
            "backend_logic/sessions/turn/input/transform/wrap.py": _IDENTITY_TRANSFORM,
            "tests/test_identity.py": speech_test("not what the identity wrapper returns"),
        },
    ).write(tmp_path / "failing")
    tested = cli("test", failing)
    assert tested.returncode == 1, tested.stdout
    assert "pytest: FAILED (exit 1)" in tested.stdout
    assert "1 failed" in tested.stdout


def test_a_plugin_without_tests_passes_test_and_says_so(tmp_path: Path) -> None:
    plugin = FixturePlugin(
        plugin_id="dev.cli-test.untested",
        namespace="untested",
        version="0.1.0",
        injections=[{"target": TRANSFORM, "mode": "wrap"}],
        files={"backend_logic/sessions/turn/input/transform/wrap.py": _IDENTITY_TRANSFORM},
    ).write(tmp_path / "untested")
    tested = cli("test", plugin)
    assert tested.returncode == 0, tested.stdout
    assert "pytest: skipped (the plugin has no Python files in tests/)" in tested.stdout


def test_validate_refuses_wrap_modules_the_boot_could_not_bind(tmp_path: Path) -> None:
    # Both are admissible packages; only importing them at boot would reveal the fault.
    plugin = FixturePlugin(
        plugin_id="dev.cli-test.unbindable",
        namespace="unbindable",
        version="0.1.0",
        injections=[{"target": CONTEXT, "mode": "wrap"}, {"target": TRANSFORM, "mode": "wrap"}],
        files={
            "backend_logic/roles/director/beat/context/wrap.py": """
                from .run import run as core_run


                async def wrap(original_run: object) -> object:
                    return core_run
            """,
            "backend_logic/sessions/turn/input/transform/wrap.py": """
                def wrapper() -> None:
                    pass
            """,
        },
    ).write(tmp_path / "unbindable")

    validated = cli("validate", plugin)
    assert validated.returncode == 1, validated.stdout
    context = Path(*CONTEXT.split(".")) / "wrap.py"
    transform = Path(*TRANSFORM.split(".")) / "wrap.py"
    assert validated.stdout.splitlines() == [
        f"error: {context}: wrap must be a plain def that returns the run",
        f"error: {context}: imports {CONTEXT}.run; a wrapper receives it as original_run "
        "and is itself imported while that module is bound",
        f"error: {transform}: defines no top-level function wrap",
    ]
