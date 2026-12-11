"""Day-0 prerequisite `plugins/model` (requires scope), checked like `tools/plugins check/test`.

See `test_day0_scope.py` for how the workspace is compiled, type-checked and tested.
"""

from pathlib import Path

from test_day0_scope import check_plugin, compile_workspace


def test_model_plugin_types_and_tests_in_its_workspace(tmp_path: Path) -> None:
    check_plugin(["scope", "model"], tmp_path)


def test_model_wraps_only_the_application_resource_run(tmp_path: Path) -> None:
    workspace = compile_workspace(["scope", "model"], tmp_path / "workspace")
    composed = sorted(
        str(path.parent.relative_to(workspace)).replace("/", ".")
        for path in workspace.rglob("run__wrap__model.py")
    )
    assert composed == ["backend_logic.runtime.application"]
    assert (workspace / "backend_logic/extensions/model/call/run.py").is_file()
