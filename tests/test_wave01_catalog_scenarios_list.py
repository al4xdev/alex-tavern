"""Focused production listing checks against store/scenarios.py:71-78 semantics."""

from collections.abc import Iterator
from pathlib import Path
from stat import S_IMODE

import pytest

from backend_logic.catalog.scenarios.list.container import Container
from backend_logic.catalog.scenarios.list.contracts import Input, Output
from backend_logic.catalog.scenarios.list.pipeline import Pipe
from backend_logic.catalog.scenarios.list.run import run


def test_run_lists_immediate_suffix_matches_without_reading_documents(tmp_path: Path) -> None:
    directory = tmp_path / "scenarios"
    directory.mkdir()
    for name in ("zeta.json", "Alpha.json", "story.part.json", ".hidden.json", "UPPER.JSON"):
        (directory / name).write_text("not valid JSON", encoding="utf-8")
    (directory / ".json").touch()
    (directory / "notes.txt").touch()
    nested = directory / "nested"
    nested.mkdir()
    (nested / "invisible.json").touch()
    # The source does not require is_file(), parse JSON, or resolve symlink targets.
    (directory / "folder.json").mkdir()
    (directory / "dangling.json").symlink_to(directory / "absent")

    result = run(Input(data_root=tmp_path))

    assert result == Output(names=(".hidden", "Alpha", "dangling", "folder", "story.part", "zeta"))
    assert (directory / "zeta.json").read_text(encoding="utf-8") == "not valid JSON"


def test_run_creates_missing_directory_and_returns_empty_names(tmp_path: Path) -> None:
    root = tmp_path / "new-root"

    assert run(Input(data_root=root)).names == ()
    directory = root / "scenarios"
    assert directory.is_dir()
    assert S_IMODE(directory.stat().st_mode) & 0o077 == 0
    assert run(Input(data_root=root)).names == ()


def test_existing_directory_permissions_are_preserved(tmp_path: Path) -> None:
    directory = tmp_path / "scenarios"
    directory.mkdir()
    directory.chmod(0o750)

    assert run(Input(data_root=tmp_path)).names == ()
    assert S_IMODE(directory.stat().st_mode) == 0o750


def test_resolution_is_lexical_and_does_not_create_paths(tmp_path: Path) -> None:
    initial = Input(data_root=tmp_path / "absent")
    pipe = Pipe.get(initial)

    assert pipe.resolve_directory(relative="nested/scenarios") is pipe
    assert pipe.container.input is initial
    assert pipe.container.directory == initial.data_root / "nested" / "scenarios"
    assert not initial.data_root.exists()
    for relative in ("../escape", "nested/../../escape", str(tmp_path / "absolute")):
        with pytest.raises(ValueError, match="beneath the data root"):
            Pipe.get(initial).resolve_directory(relative=relative)
    assert not initial.data_root.exists()


def test_directory_creation_failure_propagates(tmp_path: Path) -> None:
    (tmp_path / "scenarios").write_text("occupied", encoding="utf-8")

    with pytest.raises(FileExistsError):
        run(Input(data_root=tmp_path))
    assert (tmp_path / "scenarios").read_text(encoding="utf-8") == "occupied"


def test_read_failure_is_not_an_empty_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = PermissionError("synthetic directory access denial")
    attempted: list[Path] = []

    def denied(directory: Path) -> Iterator[Path]:
        attempted.append(directory)
        raise error

    monkeypatch.setattr(Path, "iterdir", denied)
    with pytest.raises(PermissionError) as caught:
        run(Input(data_root=tmp_path))
    assert caught.value is error
    assert attempted == [tmp_path / "scenarios"]


def test_partial_iteration_failure_does_not_publish_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def partial(directory: Path) -> Iterator[Path]:
        yield directory / "first.json"
        raise OSError("synthetic partial enumeration")

    monkeypatch.setattr(Path, "iterdir", partial)
    pipe = Pipe()
    pipe.container.directory = tmp_path
    with pytest.raises(OSError, match="partial enumeration"):
        pipe.read_entries()
    assert pipe.container.entries is None
    assert pipe.container.names is None


def test_post_read_segment_preserves_entries_and_uses_requested_suffix(tmp_path: Path) -> None:
    pipe = Pipe.get(Input(data_root=tmp_path))
    entries = (tmp_path / "z.scene", tmp_path / "a.scene", tmp_path / "skip.json")
    pipe.container.entries = entries

    assert pipe.select_names(suffix=".scene") is pipe
    assert pipe.container.names == ("z", "a")
    assert pipe.sort_names() is pipe
    output = pipe.materialize()
    assert output.names == ("a", "z")
    assert pipe.container.entries is entries
    assert pipe.materialize() == output
    output.names = ("changed",)
    assert pipe.container.names == ("a", "z")


def test_empty_segment_is_distinct_from_missing_stage() -> None:
    pipe = Pipe()
    assert pipe.container == Container()
    with pytest.raises(RuntimeError, match="input is required"):
        pipe.resolve_directory(relative="scenarios")
    with pytest.raises(RuntimeError, match="directory is required"):
        pipe.prepare_directory(mode=0o700)
    with pytest.raises(RuntimeError, match="directory is required"):
        pipe.read_entries()
    with pytest.raises(RuntimeError, match="entries are required"):
        pipe.select_names(suffix=".json")
    with pytest.raises(RuntimeError, match="names are required"):
        pipe.sort_names()
    with pytest.raises(RuntimeError, match="names are required"):
        pipe.materialize()

    pipe.container.entries = ()
    assert pipe.select_names(suffix=".json").sort_names().materialize().names == ()


def test_invocations_do_not_share_containers_or_cache_names(tmp_path: Path) -> None:
    initial = Input(data_root=tmp_path)
    first = Pipe.get(initial)
    second = Pipe.get(initial)
    assert first.container is not second.container
    assert run(initial).names == ()
    (tmp_path / "scenarios" / "new.json").touch()
    assert run(initial).names == ("new",)
    assert first.container.entries is None
    assert second.container.names is None
