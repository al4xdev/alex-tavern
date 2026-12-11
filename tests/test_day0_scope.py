"""Day-0 prerequisite `plugins/scope`, checked the way `tools/plugins` checks a plugin.

The plugin and its requirements are admitted, ordered, planned against this repository and
projected into a temporary workspace (core plus the composed wraps on disk). mypy (this
repository's configuration) then checks the whole workspace, so every wrapper is checked
against the real core run it wraps and every core consumer against the wrapped type, and the
plugin's own tests run there in a fresh interpreter. This process never installs a finder.
"""

import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from backend_logic.plugins.inject.plan.contracts import Input as PlanInput
from backend_logic.plugins.inject.plan.run import run as plan
from backend_logic.plugins.ordering.contracts import Candidate
from backend_logic.plugins.ordering.contracts import Input as OrderingInput
from backend_logic.plugins.ordering.run import run as order
from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.project.contracts import Input as ProjectInput
from backend_logic.plugins.project.run import run as project

REPOSITORY = Path(__file__).resolve().parents[1]


def compile_workspace(plugins: Sequence[str], workspace: Path) -> Path:
    """Project `plugins` (requirements first, the plugin under test last) with its tests."""
    packages = [admit(REPOSITORY / "plugins" / name) for name in plugins]
    ordering = order(
        OrderingInput(
            candidates=tuple(
                Candidate(manifest=item.manifest, rank=rank) for rank, item in enumerate(packages)
            ),
            disabled=frozenset(),
        )
    )
    assert not ordering.excluded, ordering.excluded
    by_id = {item.manifest.plugin_id: item for item in packages}
    injection = plan(
        PlanInput(
            core_root=REPOSITORY,
            packages=tuple(by_id[plugin_id] for plugin_id in ordering.ordered),
            loaded_modules=frozenset(),
        )
    )
    assert not injection.excluded, injection.excluded
    root = project(ProjectInput(plan=injection, workspace=workspace)).root
    shutil.copytree(
        REPOSITORY / "plugins" / plugins[-1] / "tests",
        root / "tests",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    return root


def check_types(workspace: Path, scratch: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            str(REPOSITORY / ".venv/bin/mypy"),
            "--config-file",
            str(REPOSITORY / "pyproject.toml"),
            "--cache-dir",
            str(scratch / "mypy-cache"),
            "backend_logic",
            "backend_frontend",
            "tests",
        ],
        cwd=workspace,
        env={**os.environ, "MYPYPATH": str(workspace)},
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


def run_tests(workspace: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-o",
            "asyncio_mode=auto",
            "--rootdir",
            str(workspace),
            "tests",
        ],
        cwd=workspace,
        env={**os.environ, "PYTHONPATH": str(workspace), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


def check_plugin(plugins: Sequence[str], tmp_path: Path) -> None:
    workspace = compile_workspace(plugins, tmp_path / "workspace")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    typed = check_types(workspace, scratch)
    assert typed.returncode == 0, typed.stdout + typed.stderr
    tested = run_tests(workspace)
    assert tested.returncode == 0, tested.stdout + tested.stderr


def test_scope_plugin_types_and_tests_in_its_workspace(tmp_path: Path) -> None:
    check_plugin(["scope"], tmp_path)


def test_scope_wraps_every_operation_entry_run(tmp_path: Path) -> None:
    workspace = compile_workspace(["scope"], tmp_path / "workspace")
    composed = sorted(
        str(path.parent.relative_to(workspace)).replace("/", ".")
        for path in workspace.rglob("run__wrap__scope.py")
    )
    assert composed == [
        "backend_logic.commands.execute",
        "backend_logic.sessions.compaction.manual",
        "backend_logic.sessions.compaction.restore",
        "backend_logic.sessions.openings",
        "backend_logic.sessions.presentation.retry",
        "backend_logic.sessions.publish",
        "backend_logic.sessions.reader.history",
        "backend_logic.sessions.reader.read",
        "backend_logic.sessions.setup",
        "backend_logic.sessions.start",
        "backend_logic.sessions.state.load",
        "backend_logic.sessions.suggest.actions",
        "backend_logic.sessions.turn.execute",
        "backend_logic.sessions.undo",
    ]
