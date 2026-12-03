"""Guard the dependency direction before implementation grows around it."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGIC = ROOT / "backend_logic"
HTTP = ROOT / "backend_frontend"


def imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    result: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            result.append(node.module)
    return result


def test_logic_does_not_import_http_or_old_backend() -> None:
    forbidden = {"backend_frontend", "fastapi", "starlette", "src"}
    violations = [
        (str(path.relative_to(ROOT)), module)
        for path in LOGIC.rglob("*.py")
        for module in imports(path)
        if module.split(".")[0] in forbidden
    ]
    assert not violations


def test_http_calls_public_logic_not_pipeline_internals() -> None:
    violations = []
    for path in HTTP.rglob("*.py"):
        for module in imports(path):
            pieces = module.split(".")
            if pieces[0] == "src":
                violations.append((path, module))
            if pieces[0] == "backend_logic" and any(
                part in {"pipeline", "helpers", "persistence", "storage"} or part.startswith("_")
                for part in pieces[1:]
            ):
                violations.append((path, module))
    assert not violations


def test_run_modules_contain_a_real_run_definition() -> None:
    for path in LOGIC.rglob("run.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assert any(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "run"
            for node in tree.body
        ), f"{path.relative_to(ROOT)} must own its composition, not just re-export it"


def test_application_package_imports_do_not_open_data_or_network(tmp_path: Path) -> None:
    script = """
import pathlib
import socket
import sys

root = pathlib.Path(sys.argv[1]).resolve()

def audit(event, args):
    if event.startswith('socket.'):
        raise AssertionError('Package import attempted network access')
    if event == 'open' and isinstance(args[0], (str, bytes)):
        path = pathlib.Path(args[0].decode() if isinstance(args[0], bytes) else args[0])
        if '.data' in path.parts or '.dumps' in path.parts:
            raise AssertionError('Package import attempted private data access')
        if path.resolve().is_relative_to(root):
            raise AssertionError('Package import attempted runtime data access')

sys.addaudithook(audit)
import importlib
import pkgutil
import backend_logic
import backend_frontend
import backend_logic.catalog
import backend_logic.world
import backend_logic.sessions
import backend_logic.presentation
import backend_logic.conversation
import backend_logic.runtime.bootstrap
import backend_logic.runtime.config
import backend_logic.runtime.providers
import backend_logic.runtime.application
import backend_logic.runtime.model
import backend_logic.plugins
import backend_logic.roles
import backend_logic.llm.target
import backend_logic.llm.credentials
import backend_logic.llm.structured
import backend_logic.llm.request
import backend_logic.llm.transport
import backend_logic.llm.response
import backend_logic.llm.exchange
import backend_logic.llm.call
import backend_logic.llm.evidence
import backend_logic.llm.providers
import backend_logic.llm.estimate

packages = (
    backend_frontend,
    backend_logic.catalog, backend_logic.world,
    backend_logic.sessions,
    backend_logic.presentation,
    backend_logic.conversation,
    backend_logic.runtime.bootstrap, backend_logic.runtime.config,
    backend_logic.runtime.providers,
    backend_logic.runtime.application, backend_logic.runtime.model,
    backend_logic.plugins,
    backend_logic.roles,
    backend_logic.llm.target, backend_logic.llm.credentials,
    backend_logic.llm.structured,
    backend_logic.llm.request,
    backend_logic.llm.transport,
    backend_logic.llm.response,
    backend_logic.llm.exchange,
    backend_logic.llm.call,
    backend_logic.llm.evidence,
    backend_logic.llm.providers,
    backend_logic.llm.estimate,
)
for package in packages:
    spec = package.__spec__
    if spec is None or spec.submodule_search_locations is None:
        raise AssertionError('Expected an importable package')
    for module in pkgutil.walk_packages(spec.submodule_search_locations, package.__name__ + '.'):
        importlib.import_module(module.name)
assert not list(root.iterdir())
"""
    environment = {**os.environ, "ROLEPLAY_DATA_DIR": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(tmp_path)],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_owner_data_and_private_references_are_git_ignored() -> None:
    result = subprocess.run(
        ["git", "check-ignore", ".data/config.json", ".dumps/bootstrap-receipt.json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [".data/config.json", ".dumps/bootstrap-receipt.json"]
