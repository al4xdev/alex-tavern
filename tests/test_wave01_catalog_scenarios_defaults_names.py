"""Production discovery against isolated assets; no original imports or content decoding."""

from pathlib import Path

import pytest

from backend_logic.catalog.scenarios.defaults.names.contracts import Input, Output
from backend_logic.catalog.scenarios.defaults.names.pipeline import Pipe
from backend_logic.catalog.scenarios.defaults.names.run import run
from backend_logic.storage.paths import UnsafePathError


def test_run_matches_source_suffix_stem_and_sort_semantics(tmp_path: Path) -> None:
    directory = tmp_path / "scenarios"
    directory.mkdir()
    for filename in ("zeta.json", "Alpha.json", "alpha.extra.json", ".hidden.json"):
        (directory / filename).write_bytes(b"not JSON: discovery must not decode")
    for filename in ("ignore.JSON", "ignore.json.bak", ".json", "README"):
        (directory / filename).touch()
    (directory / "directory.json").mkdir()
    (directory / "directory.json" / "nested.json").touch()
    (directory / "dangling.json").symlink_to(directory / "absent")
    initial = Input(assets_root=tmp_path)

    result = run(initial)

    assert result == Output(
        names=(".hidden", "Alpha", "alpha.extra", "dangling", "directory", "zeta")
    )
    assert initial.assets_root == tmp_path
    assert (directory / "zeta.json").read_bytes() == b"not JSON: discovery must not decode"
    assert tuple(tmp_path.iterdir()) == (directory,)


def test_empty_existing_directory_is_valid(tmp_path: Path) -> None:
    (tmp_path / "scenarios").mkdir()
    assert run(Input(tmp_path)) == Output(())


def test_missing_directory_propagates_without_creating_it(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        run(Input(tmp_path))
    assert tuple(tmp_path.iterdir()) == ()


def test_non_directory_propagates_without_modification(tmp_path: Path) -> None:
    path = tmp_path / "scenarios"
    path.write_text("not a directory", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        run(Input(tmp_path))
    assert path.read_text(encoding="utf-8") == "not a directory"


def test_preparation_is_lexical_and_invalid_paths_are_rejected(tmp_path: Path) -> None:
    root = tmp_path / "absent-assets"
    initial = Input(root)
    pipe = Pipe.get(initial)
    assert pipe.resolve_directory(relative="nested/scenarios") is pipe
    assert pipe.container.directory == root / "nested" / "scenarios"
    assert not root.exists()
    assert pipe.container.input is initial
    assert pipe.container.entries is None
    assert pipe.container.names is None
    for relative in ("", ".", "..", "../escape", "/absolute", "a/../b", "a//b", "a\\b"):
        rejected = Pipe.get(initial)
        with pytest.raises(UnsafePathError):
            rejected.resolve_directory(relative=relative)
        assert rejected.container.directory is None


def test_read_rejects_symlink_directory_before_listing(tmp_path: Path) -> None:
    assets = tmp_path / "assets"
    assets.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.json").touch()
    (assets / "scenarios").symlink_to(outside, target_is_directory=True)
    pipe = Pipe.get(Input(assets)).resolve_directory(relative="scenarios")
    with pytest.raises(UnsafePathError):
        pipe.read_entries()
    assert pipe.container.entries is None
    assert pipe.container.names is None


def test_stage_preconditions_fail_explicitly() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="requires input"):
        pipe.resolve_directory(relative="scenarios")
    with pytest.raises(RuntimeError, match="requires a directory"):
        pipe.read_entries()
    with pytest.raises(RuntimeError, match="requires entries"):
        pipe.select_names(suffix=".json")
    with pytest.raises(RuntimeError, match="requires names"):
        pipe.sort_names()
    with pytest.raises(RuntimeError, match="requires names"):
        pipe.materialize()


def test_mid_pipeline_uses_explicit_suffix_and_preserves_entries(tmp_path: Path) -> None:
    pipe = Pipe.get(Input(tmp_path))
    entries = (tmp_path / "zeta.txt", tmp_path / "ignore.json", tmp_path / "Alpha.txt")
    pipe.container.entries = entries
    assert pipe.select_names(suffix=".txt") is pipe
    assert pipe.container.names == ("zeta", "Alpha")
    assert pipe.sort_names() is pipe
    first = pipe.materialize()
    assert first == Output(("Alpha", "zeta"))
    assert pipe.materialize() == first
    assert pipe.container.entries is entries
    assert Pipe().container.names is None
