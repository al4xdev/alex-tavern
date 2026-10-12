"""Plugin author tests overlay declared requirements without editing core deps."""

from subprocess import CompletedProcess
from types import SimpleNamespace

from tools import plugin_author


def test_manifest_dependencies_passed_to_uv(tmp_path, monkeypatch):
    package = tmp_path / "plugin"
    (package / "tests").mkdir(parents=True)
    monkeypatch.setattr(plugin_author, "validate_plugin", lambda package: {"valid": True})
    monkeypatch.setattr(
        plugin_author,
        "load_manifest",
        lambda package: SimpleNamespace(python_dependencies=("PyJWT[crypto]>=2.10,<3",)),
    )
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return CompletedProcess(command, 0, stdout="ok", stderr="")

    monkeypatch.setattr(plugin_author.subprocess, "run", run)
    plugin_author.test_plugin(package)
    command = calls[0]
    index = command.index("--with")
    assert command[index + 1] == "PyJWT[crypto]>=2.10,<3"
    assert command[index + 2] == "python"
