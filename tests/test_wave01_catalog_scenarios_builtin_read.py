"""Exercise the builtin reader with real temporary assets and a typed decoder seam."""

import json
from pathlib import Path

import pytest

from backend_logic.catalog.scenarios.builtin.read.contracts import Input
from backend_logic.catalog.scenarios.builtin.read.pipeline import Pipe
from backend_logic.catalog.scenarios.builtin.read.run import run
from backend_logic.catalog.scenarios.contracts import ScenarioDefinition, SceneDefinition
from backend_logic.catalog.scenarios.decode import run as decoding
from backend_logic.catalog.scenarios.decode.contracts import Input as DecodeInput
from backend_logic.catalog.scenarios.decode.contracts import Output as DecodeOutput
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.paths import UnsafePathError


def test_real_run_reads_exact_asset_and_materializes_child_definition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "scenarios"
    directory.mkdir()
    assets = FileStore(tmp_path)
    seen: list[DecodeInput] = []

    for name in ("Café at dusk", " Mixed.Case ", "ending.json", ".hidden"):
        location = f"Room for {name}"
        document: JsonValue = {"scene": {"location": location}}
        definition = ScenarioDefinition(scene=SceneDefinition(location=location))
        path = directory / f"{name}.json"
        payload = json.dumps(document, ensure_ascii=False)
        path.write_text(payload, encoding="utf-8")

        def decode(
            initial: DecodeInput,
            expected_document: JsonValue = document,
            expected_definition: ScenarioDefinition = definition,
        ) -> DecodeOutput:
            assert initial.document == expected_document
            seen.append(initial)
            return DecodeOutput(expected_definition)

        monkeypatch.setattr(decoding, "run", decode)
        initial = Input(name)
        result = run(initial, assets=assets)

        assert result.definition is definition
        assert initial.name == name
        assert path.read_text(encoding="utf-8") == payload
    assert len(seen) == 4
    assert len(tuple(directory.iterdir())) == 4


def test_invalid_names_fail_before_reading_or_decoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_decode(initial: DecodeInput) -> DecodeOutput:
        raise AssertionError("invalid name reached the decoder")

    monkeypatch.setattr(decoding, "run", unexpected_decode)
    for name in ("", ".", "..", "../escape", "/absolute", "a/b", "a\\b", "a\0b", "a:b"):
        with pytest.raises(UnsafePathError):
            run(Input(name), assets=FileStore(tmp_path))
    assert tuple(tmp_path.iterdir()) == ()


def test_missing_asset_propagates_without_creating_directories_or_decoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_decode(initial: DecodeInput) -> DecodeOutput:
        raise AssertionError("missing asset reached the decoder")

    monkeypatch.setattr(decoding, "run", unexpected_decode)
    with pytest.raises(FileNotFoundError):
        run(Input("missing"), assets=FileStore(tmp_path))
    assert tuple(tmp_path.iterdir()) == ()


def test_corrupt_json_propagates_before_decoder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "scenarios"
    directory.mkdir()
    path = directory / "broken.json"
    path.write_text("{broken", encoding="utf-8")

    def unexpected_decode(initial: DecodeInput) -> DecodeOutput:
        raise AssertionError("corrupt JSON reached the decoder")

    monkeypatch.setattr(decoding, "run", unexpected_decode)
    with pytest.raises(json.JSONDecodeError):
        run(Input("broken"), assets=FileStore(tmp_path))
    assert path.read_text(encoding="utf-8") == "{broken"


def test_null_document_is_read_then_rejected_by_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "scenarios"
    directory.mkdir()
    (directory / "null.json").write_text("null", encoding="utf-8")
    failure = ValueError("decoder rejected JSON null")
    seen: list[DecodeInput] = []

    def reject(initial: DecodeInput) -> DecodeOutput:
        seen.append(initial)
        assert initial.document is None
        raise failure

    monkeypatch.setattr(decoding, "run", reject)
    pipe = Pipe.get(Input("null"))
    pipe.validate_name().resolve_path(directory="scenarios", suffix=".json")
    pipe.read_document(assets=FileStore(tmp_path))
    assert pipe.container.document == DecodeInput(None)
    with pytest.raises(ValueError) as caught:
        pipe.decode_definition()
    assert caught.value is failure
    assert seen == [DecodeInput(None)]
    assert pipe.container.definition is None
    with pytest.raises(RuntimeError, match="decoded definition"):
        pipe.materialize()


class UnreadableAssets(FileStore):
    def __init__(self, root: Path, failure: OSError) -> None:
        super().__init__(root)
        self.failure = failure
        self.reads: list[str] = []

    def read_json(self, relative: str) -> JsonValue:
        self.reads.append(relative)
        raise self.failure


def test_io_failure_propagates_once_without_fallback(tmp_path: Path) -> None:
    failure = PermissionError("synthetic read denial")
    assets = UnreadableAssets(tmp_path, failure)
    with pytest.raises(PermissionError) as caught:
        run(Input("denied"), assets=assets)
    assert caught.value is failure
    assert assets.reads == ["scenarios/denied.json"]
    assert tuple(tmp_path.iterdir()) == ()


def test_symlink_asset_is_rejected_without_reading_target(tmp_path: Path) -> None:
    directory = tmp_path / "scenarios"
    directory.mkdir()
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    (directory / "linked.json").symlink_to(target)
    with pytest.raises(UnsafePathError, match="symlinks"):
        run(Input("linked"), assets=FileStore(tmp_path))
    assert target.read_text(encoding="utf-8") == "{}"


def test_missing_stages_fail_explicitly_and_instances_are_independent(tmp_path: Path) -> None:
    pipe = Pipe()
    other = Pipe.get(Input("other"))
    assert pipe.container is not other.container
    assert pipe.container.input is None
    assert pipe.container.relative_path is None
    assert pipe.container.document is None
    assert pipe.container.definition is None
    with pytest.raises(RuntimeError, match="requires input"):
        pipe.validate_name()
    with pytest.raises(RuntimeError, match="requires input"):
        pipe.resolve_path(directory="scenarios", suffix=".json")
    with pytest.raises(RuntimeError, match="resolved path"):
        pipe.read_document(assets=FileStore(tmp_path))
    with pytest.raises(RuntimeError, match="read document"):
        pipe.decode_definition()
    with pytest.raises(RuntimeError, match="decoded definition"):
        pipe.materialize()
    other.container.definition = ScenarioDefinition(narrator_directives="Private authored cue")
    assert other.materialize().definition is other.container.definition
    assert other.materialize().definition is other.container.definition
    assert pipe.container.definition is None
