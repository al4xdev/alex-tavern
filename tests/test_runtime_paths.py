"""Explicit roots never select copied data, the old checkout, or environment defaults."""

import os
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from backend_logic.runtime import RuntimePaths
from backend_logic.storage import UnsafePathError


def test_explicit_roots_are_values_not_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data, assets = tmp_path / "new-data", tmp_path / "new-assets"
    environment_root = tmp_path / "ignored-env"
    monkeypatch.setenv("ROLEPLAY_DATA_DIR", str(environment_root))
    paths = RuntimePaths(data_root=data, assets_root=assets)
    assert paths.data_root == data
    assert paths.assets_root == assets
    assert not list(tmp_path.iterdir())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ROLEPLAY_DATA_DIR", str(tmp_path / "different-env"))
    assert paths.data_root == data
    with pytest.raises(FrozenInstanceError):
        paths.data_root = tmp_path  # type: ignore[misc]


@pytest.mark.parametrize("root", [Path("relative"), Path("."), Path("/tmp/../escape")])
def test_roots_reject_implicit_cwd_and_traversal(tmp_path: Path, root: Path) -> None:
    with pytest.raises(UnsafePathError):
        RuntimePaths(root, tmp_path)
    with pytest.raises(UnsafePathError):
        RuntimePaths(tmp_path, root)


def test_roots_reject_symlink_before_resolution(tmp_path: Path) -> None:
    original = tmp_path / "synthetic-original"
    original.mkdir()
    marker = original / "untouched"
    marker.write_bytes(b"old")
    link = tmp_path / "link"
    link.symlink_to(original, target_is_directory=True)
    for root in (link, link / "descendant"):
        with pytest.raises(UnsafePathError):
            RuntimePaths(root, tmp_path)
        with pytest.raises(UnsafePathError):
            RuntimePaths(tmp_path, root)
    assert marker.read_bytes() == b"old"
    assert list(original.iterdir()) == [marker]


def test_dangling_root_symlink_is_rejected(tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "absent")
    with pytest.raises(UnsafePathError):
        RuntimePaths(link, tmp_path)
    assert not (tmp_path / "absent").exists()


def test_storage_and_runtime_imports_have_no_runtime_effects(tmp_path: Path) -> None:
    project = Path(__file__).resolve().parents[1]
    # The audit guard forbids even opening the original checkout or private data.
    # It does not inspect, import, or execute any original module.
    script = r"""
import os
import pathlib
import sys

project = pathlib.Path(sys.argv[1])
original = project.with_name("alex-tavern")
runtime = pathlib.Path(sys.argv[2])

def audit(event, args):
    if event.startswith("socket.") or event in {"os.mkdir", "os.remove", "os.rename"}:
        raise AssertionError("Import caused runtime effects")
    if event == "open" and isinstance(args[0], (str, bytes)):
        value = args[0].decode() if isinstance(args[0], bytes) else args[0]
        path = pathlib.Path(value)
        if not path.is_absolute():
            path = project / path
        if path.is_relative_to(original) or path.is_relative_to(runtime):
            raise AssertionError("Import accessed protected runtime")
        if ".data" in path.parts or ".dumps" in path.parts:
            raise AssertionError("Import accessed private data")
        flags = args[2]
        if isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            raise AssertionError("Import opened file for writing")

sys.addaudithook(audit)
import backend_logic.runtime
import backend_logic.runtime.paths
import backend_logic.storage
import backend_logic.storage.files
import backend_logic.storage.locks
assert not any(name == "src" or name.startswith("src.") for name in sys.modules)
assert not any(name.startswith(("fastapi", "backend_frontend")) for name in sys.modules)
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(project), str(tmp_path)],
        cwd=project,
        env={**os.environ, "ROLEPLAY_DATA_DIR": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not list(tmp_path.iterdir())
