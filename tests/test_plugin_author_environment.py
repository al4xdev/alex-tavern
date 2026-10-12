"""Authoring MCP must exercise plugins with the canonical core dependencies."""

from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace

from tools import plugin_author


def test_plugin_tests_use_core_project_from_sibling_cwd(tmp_path, monkeypatch):
    package = tmp_path / "package"
    (package / "tests").mkdir(parents=True)
    monkeypatch.setattr(plugin_author, "validate_plugin", lambda package: {"valid": True})
    monkeypatch.setattr(
        plugin_author, "load_manifest", lambda package: SimpleNamespace(python_dependencies=())
    )
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return CompletedProcess(command, 0, stdout="offline passed", stderr="")

    monkeypatch.setattr(plugin_author.subprocess, "run", run)
    monkeypatch.chdir(tmp_path)
    result = plugin_author.test_plugin(package)
    core = Path(plugin_author.__file__).resolve().parents[1]
    command, options = calls[0]
    assert command == [
        "uv",
        "run",
        "--project",
        str(core),
        "python",
        "-m",
        "pytest",
        str(package / "tests"),
    ]
    assert options["cwd"] == core
    assert options["check"] is True
    assert result["tests"] == "offline passed"
