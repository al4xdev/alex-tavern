"""Requirements are found by id under a plugins root, compiled inner-first and gated together."""

import shutil
from pathlib import Path

from test_plugin_cli_fakes import TRANSFORM, base_plugin, cli, main_plugin, wrong_plugin
from test_plugins2_fakes import write_files


def test_requirements_resolve_from_the_plugins_root_and_compile_inner_first(
    tmp_path: Path,
) -> None:
    root = tmp_path / "plugins"
    base_plugin().write(root / "base")
    main = main_plugin().write(root / "main")

    validated = cli("validate", main, "--plugins-root", root)
    assert validated.returncode == 0, validated.stdout
    assert f"requires dev.cli-test.base 1.0.0 at {root / 'base'}" in validated.stdout

    workspace = tmp_path / "workspace"
    compiled = cli("compile", main, "--out", workspace, "--plugins-root", root)
    assert compiled.returncode == 0, compiled.stdout
    assert "plan order: dev.cli-test.base 1.0.0, dev.cli-test.main 0.1.0" in compiled.stdout
    transform = workspace.joinpath(*TRANSFORM.split("."))
    generated = (transform / "run.py").read_text(encoding="utf-8")
    assert "run = _wrap__main(_wrap__base(_core_run))" in generated
    assert {path.name for path in transform.iterdir() if path.suffix == ".py"} == {
        "__init__.py",
        "run.py",
        "run__core.py",
        "run__wrap__base.py",
        "run__wrap__main.py",
    }
    assert (workspace / "backend_logic/extensions/base/__init__.py").is_file()
    # Only the plugin's own tests become the workspace tests; configuration comes from core.
    assert sorted(path.name for path in (workspace / "tests").iterdir()) == ["test_main.py"]
    assert (workspace / "pyproject.toml").is_file()
    assert (workspace / "conftest.py").is_file()
    for line in (
        f"  {Path(*TRANSFORM.split('.')) / 'run.py'}  <- generated: run__core <- "
        "run__wrap__base (dev.cli-test.base) <- run__wrap__main (dev.cli-test.main)",
        f"  backend_logic/extensions/base/  <- {root / 'base/backend_logic/extensions/base'} "
        "(dev.cli-test.base)",
        f"  tests/  <- {main / 'tests'}",
    ):
        assert line in compiled.stdout.splitlines(), (line, compiled.stdout)

    again = cli("compile", main, "--out", workspace, "--plugins-root", root)
    assert again.returncode == 1
    assert "exists and is not an empty directory" in again.stdout

    tested = cli("test", main, "--plugins-root", root)
    assert tested.returncode == 0, tested.stdout
    assert "1 passed" in tested.stdout


def test_missing_incompatible_and_broken_requirements_are_reported(tmp_path: Path) -> None:
    root = tmp_path / "plugins"
    main = main_plugin().write(tmp_path / "main")

    missing = cli("validate", main, "--plugins-root", root)
    assert missing.returncode == 1
    assert (
        "error: requirement: dev.cli-test.main requires dev.cli-test.base ^1.0.0: "
        f"no plugin with that id under {root}"
    ) in missing.stdout
    assert (
        "error: excluded dev.cli-test.main: missing_requirement: requires dev.cli-test.base "
        "^1.0.0, which is not active"
    ) in missing.stdout

    # A directory that fails admission may be the missing plugin: say why it was skipped.
    write_files(root / "broken", {"plugin.json": "{not json"})
    broken = cli("validate", main, "--plugins-root", root)
    assert broken.returncode == 1
    assert "(directories that failed admission there: broken/: plugin.json is not" in (
        broken.stdout
    )

    shutil.move(root / "broken", tmp_path / "broken-moved")
    base_plugin(version="2.0.0").write(root / "base")
    incompatible = cli("validate", main, "--plugins-root", root)
    assert incompatible.returncode == 1
    assert (
        "error: requirement: dev.cli-test.main requires dev.cli-test.base ^1.0.0: "
        f"{root / 'base'} has version 2.0.0"
    ) in incompatible.stdout
    assert "incompatible_requirement" in incompatible.stdout

    compiled = cli("compile", main, "--out", tmp_path / "workspace", "--plugins-root", root)
    assert compiled.returncode == 1
    assert not (tmp_path / "workspace").exists()


def test_check_all_gates_every_plugin_directory_of_a_root(tmp_path: Path) -> None:
    root = tmp_path / "plugins"
    base_plugin().write(root / "base")
    main_plugin().write(root / "main")
    wrong_plugin().write(root / "wrong")
    write_files(root / "experiences", {"default.json": "{}"})
    write_files(root / "half-written", {"README.txt": "no plugin.json yet"})

    gated = cli("check-all", "--plugins-root", root)
    assert gated.returncode == 1, gated.stdout
    lines = gated.stdout.splitlines()
    assert lines[0] == f"check-all: 4 plugin directories under {root}"
    summary = lines[lines.index("summary:") + 1 :]
    assert summary == [
        "  ok      base/",
        "  FAILED  half-written/",
        "  ok      main/",
        "  FAILED  wrong/",
        "2 passed, 2 failed",
    ]
    assert "error: " in gated.stdout and "plugin.json is missing" in gated.stdout

    missing_root = cli("check-all", "--plugins-root", tmp_path / "nowhere")
    assert missing_root.returncode == 1
    assert "is not a directory" in missing_root.stdout
