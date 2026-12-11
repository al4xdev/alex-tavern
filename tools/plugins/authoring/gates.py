"""mypy and pytest over a compiled workspace, each in a subprocess whose cwd is the workspace.

Both use the repository `.venv` (the plugin's `python.dependencies` are not installed there)
and the workspace's copied `pyproject.toml`, so the plugin is checked under exactly the core
configuration. The workspace is the only import root: nothing resolves to the repository.
"""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class GateRun:
    """`skipped` says why nothing was checked (the gate then passes)."""

    name: str
    returncode: int
    output: str
    skipped: str | None

    @property
    def passed(self) -> bool:
        return self.returncode == 0


def venv_tool(repository: Path, name: str) -> Path:
    tool = repository / ".venv" / "bin" / name
    if not tool.is_file():
        raise FileNotFoundError(f"{tool} is missing; run `uv sync` in {repository}")
    return tool


def _environment(workspace: Path) -> dict[str, str]:
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(workspace)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    # Tests never see a real data root; the copied conftest also isolates each test.
    environment["ROLEPLAY_DATA_DIR"] = str(workspace / ".test-data")
    environment.pop("MYPYPATH", None)
    return environment


def _python_files(directory: Path) -> bool:
    return directory.is_dir() and any(directory.rglob("*.py"))


def run_mypy(repository: Path, workspace: Path, *, cache_dir: Path) -> GateRun:
    applications = ("backend_logic", "backend_frontend")
    targets = [name for name in applications if (workspace / name).is_dir()]
    if _python_files(workspace / "tests"):
        targets.append("tests")
    command = [str(venv_tool(repository, "mypy")), "--cache-dir", str(cache_dir)]
    if not (workspace / "pyproject.toml").is_file():
        command += ["--strict", "--disallow-any-explicit"]
    completed = subprocess.run(
        [*command, *targets],
        cwd=workspace,
        env=_environment(workspace),
        capture_output=True,
        text=True,
        check=False,
    )
    return GateRun("mypy", completed.returncode, completed.stdout + completed.stderr, None)


def run_pytest(repository: Path, workspace: Path) -> GateRun:
    if not _python_files(workspace / "tests"):
        return GateRun("pytest", 0, "", "the plugin has no Python files in tests/")
    python = venv_tool(repository, "python")
    completed = subprocess.run(
        [str(python), "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
        cwd=workspace,
        env=_environment(workspace),
        capture_output=True,
        text=True,
        check=False,
    )
    output = completed.stdout + completed.stderr
    # pytest exit code 5: collection found no tests. Not a failure, but said explicitly.
    if completed.returncode == 5:
        return GateRun("pytest", 0, output, "pytest collected no tests in tests/")
    return GateRun("pytest", completed.returncode, output, None)
