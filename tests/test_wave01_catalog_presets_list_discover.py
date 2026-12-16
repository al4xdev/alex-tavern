"""Real discovery with synthetic files; no record codec or source-app imports."""

from collections.abc import Iterator
from pathlib import Path
from stat import S_IMODE

import pytest

from backend_logic.catalog.presets.list.contracts import Candidate
from backend_logic.catalog.presets.list.discover.contracts import Input
from backend_logic.catalog.presets.list.discover.pipeline import Pipe
from backend_logic.catalog.presets.list.discover.run import run


def test_run_orders_each_source_and_preserves_raw_stems(tmp_path: Path) -> None:
    user_root = tmp_path / "mutable"
    assets_root = tmp_path / "assets"
    user_directory = user_root / "presets"
    builtin_directory = assets_root / "characters"
    user_directory.mkdir(parents=True)
    builtin_directory.mkdir(parents=True)
    for name in ("zeta", "same", "alpha"):
        (builtin_directory / f"{name}.json").write_text("not JSON", encoding="utf-8")
    for name in ("same", "beta", " padded ", "UPPER", "part.one"):
        (user_directory / f"{name}.json").write_text("not JSON", encoding="utf-8")
    (user_directory / "ignored.txt").touch()
    (user_directory / "ignored.JSON").touch()
    (user_directory / "nested").mkdir()
    (user_directory / "nested" / "hidden.json").touch()
    # Source globbing does not filter directories or admit names at discovery time.
    (user_directory / "directory.json").mkdir()

    assert run(Input(user_root, assets_root)) == (
        Candidate("alpha", "builtin"),
        Candidate("same", "builtin"),
        Candidate("zeta", "builtin"),
        Candidate(" padded ", "user"),
        Candidate("UPPER", "user"),
        Candidate("beta", "user"),
        Candidate("directory", "user"),
        Candidate("part.one", "user"),
        Candidate("same", "user"),
    )
    assert (builtin_directory / "alpha.json").read_text(encoding="utf-8") == "not JSON"


def test_empty_run_creates_only_user_directory(tmp_path: Path) -> None:
    initial = Input(tmp_path / "missing" / "mutable", tmp_path / "absent-assets")

    assert run(initial) == ()
    user_directory = initial.user_root / "presets"
    assert user_directory.is_dir()
    assert S_IMODE(user_directory.stat().st_mode) & 0o077 == 0
    assert not initial.assets_root.exists()
    assert run(initial) == ()


def test_existing_user_directory_mode_is_not_changed(tmp_path: Path) -> None:
    initial = Input(tmp_path / "mutable", tmp_path / "assets")
    user_directory = initial.user_root / "presets"
    user_directory.mkdir(parents=True)
    user_directory.chmod(0o750)
    (user_directory / "kept.json").write_text("kept", encoding="utf-8")

    assert run(initial) == (Candidate("kept", "user"),)
    assert S_IMODE(user_directory.stat().st_mode) == 0o750
    assert (user_directory / "kept.json").read_text(encoding="utf-8") == "kept"


def test_directory_conflict_propagates_without_completing_preparation(tmp_path: Path) -> None:
    initial = Input(tmp_path / "mutable", tmp_path / "assets")
    initial.user_root.mkdir()
    target = initial.user_root / "presets"
    target.write_text("not a directory", encoding="utf-8")
    pipe = Pipe.get(initial)

    with pytest.raises(FileExistsError):
        pipe.prepare_user_directory(directory="presets", mode=0o700)
    assert pipe.container.user_directory is None
    assert pipe.container.candidates is None
    assert target.read_text(encoding="utf-8") == "not a directory"
    assert not initial.assets_root.exists()


def test_explicit_directories_and_patterns_flow_through_stages(tmp_path: Path) -> None:
    initial = Input(tmp_path / "mutable", tmp_path / "assets")
    builtin_directory = initial.assets_root / "bundled"
    builtin_directory.mkdir(parents=True)
    (builtin_directory / "builtin.preset").touch()
    (builtin_directory / "ignored.json").touch()
    pipe = Pipe.get(initial)
    assert pipe.prepare_user_directory(directory="custom", mode=0o700) is pipe
    user_directory = initial.user_root / "custom"
    (user_directory / "user.preset").touch()
    (user_directory / "ignored.json").touch()

    assert pipe.read_builtin_entries(directory="bundled", pattern="*.preset") is pipe
    assert pipe.read_user_entries(pattern="*.preset") is pipe
    assert pipe.order_sources() is pipe
    assert pipe.materialize() == (Candidate("builtin", "builtin"), Candidate("user", "user"))
    assert pipe.materialize() is pipe.container.candidates
    assert pipe.container.input is initial
    assert pipe.container.user_directory == user_directory
    assert pipe.container.builtin_entries == (builtin_directory / "builtin.preset",)
    assert pipe.container.user_entries == (user_directory / "user.preset",)
    assert not (initial.user_root / "presets").exists()


def test_missing_stage_state_is_not_confused_with_empty_discovery() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="requires discovery input"):
        pipe.prepare_user_directory(directory="presets", mode=0o700)
    with pytest.raises(RuntimeError, match="requires input"):
        pipe.read_builtin_entries(directory="characters", pattern="*.json")
    with pytest.raises(RuntimeError, match="requires prepared directory"):
        pipe.read_user_entries(pattern="*.json")
    with pytest.raises(RuntimeError, match="both completed discoveries"):
        pipe.order_sources()
    with pytest.raises(RuntimeError, match="ordered candidates"):
        pipe.materialize()
    pipe.container.builtin_entries = ()
    with pytest.raises(RuntimeError, match="both completed discoveries"):
        pipe.order_sources()
    pipe.container.builtin_entries = None
    pipe.container.user_entries = ()
    with pytest.raises(RuntimeError, match="both completed discoveries"):
        pipe.order_sources()
    pipe.container.builtin_entries = ()
    assert pipe.order_sources().materialize() == ()


def test_glob_iteration_failure_does_not_publish_partial_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = OSError("synthetic discovery failure")

    def broken_glob(directory: Path, pattern: str) -> Iterator[Path]:
        assert pattern == "*.json"
        yield directory / "partial.json"
        raise error

    monkeypatch.setattr(Path, "glob", broken_glob)
    pipe = Pipe.get(Input(tmp_path / "mutable", tmp_path / "assets"))
    pipe.prepare_user_directory(directory="presets", mode=0o700)
    with pytest.raises(OSError) as builtin_error:
        pipe.read_builtin_entries(directory="characters", pattern="*.json")
    assert builtin_error.value is error
    assert pipe.container.builtin_entries is None
    with pytest.raises(OSError) as user_error:
        pipe.read_user_entries(pattern="*.json")
    assert user_error.value is error
    assert pipe.container.user_entries is None
    assert pipe.container.candidates is None


def test_invocations_do_not_share_discovery_state(tmp_path: Path) -> None:
    first = Pipe.get(Input(tmp_path / "one", tmp_path / "assets-one"))
    second = Pipe.get(Input(tmp_path / "two", tmp_path / "assets-two"))
    first.container.builtin_entries = (tmp_path / "zeta.json", tmp_path / "alpha.json")
    first.container.user_entries = ()
    assert first.order_sources().materialize() == (
        Candidate("alpha", "builtin"),
        Candidate("zeta", "builtin"),
    )
    assert second.container.builtin_entries is None
    assert second.container.user_entries is None
    assert second.container.candidates is None
