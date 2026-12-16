"""Day-0 prerequisite `plugins/language` (requires scope), checked like `tools/plugins check/test`.

See `test_day0_scope.py` for how the workspace is compiled, type-checked and tested.
"""

from pathlib import Path

from test_day0_scope import check_plugin, compile_workspace


def test_language_plugin_types_and_tests_in_its_workspace(tmp_path: Path) -> None:
    check_plugin(["scope", "language"], tmp_path)


def test_language_wraps_only_the_application_resource_run(tmp_path: Path) -> None:
    workspace = compile_workspace(["scope", "language"], tmp_path / "workspace")
    composed = sorted(
        str(path.parent.relative_to(workspace)).replace("/", ".")
        for path in workspace.rglob("run__wrap__language.py")
    )
    assert composed == ["backend_logic.runtime.application"]


def test_model_and_language_compose_around_the_same_application_run(tmp_path: Path) -> None:
    workspace = compile_workspace(["scope", "model", "language"], tmp_path / "workspace")
    composed = (workspace / "backend_logic/runtime/application/run.py").read_text()
    assert "run__wrap__model" in composed and "run__wrap__language" in composed
