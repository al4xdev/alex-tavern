"""Exercise production defaults selection; only discovery/reading children are fakes."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import pytest

from backend_logic.catalog.scenarios.builtin.read import run as reading
from backend_logic.catalog.scenarios.builtin.read.contracts import Input as ReadInput
from backend_logic.catalog.scenarios.builtin.read.contracts import Output as ReadOutput
from backend_logic.catalog.scenarios.contracts import ScenarioDefinition, SceneDefinition
from backend_logic.catalog.scenarios.defaults.contracts import Input, Output
from backend_logic.catalog.scenarios.defaults.names import run as listing
from backend_logic.catalog.scenarios.defaults.names.contracts import Input as NamesInput
from backend_logic.catalog.scenarios.defaults.names.contracts import Output as NamesOutput
from backend_logic.catalog.scenarios.defaults.pipeline import Pipe
from backend_logic.catalog.scenarios.defaults.run import run
from backend_logic.storage.files import FileStore


@dataclass
class Children:
    assets: FileStore
    available: tuple[str, ...]
    definitions: dict[str, ScenarioDefinition]
    events: list[str] = field(default_factory=list)
    discovery_error: OSError | None = None
    reading_error: Exception | None = None

    def list_names(self, initial: NamesInput) -> NamesOutput:
        assert initial.assets_root == self.assets.root
        self.events.append("discover")
        if self.discovery_error is not None:
            raise self.discovery_error
        return NamesOutput(self.available)

    def read(self, initial: ReadInput, *, assets: FileStore) -> ReadOutput:
        assert assets is self.assets
        self.events.append(f"read:{initial.name}")
        if self.reading_error is not None:
            raise self.reading_error
        return ReadOutput(self.definitions[initial.name])

    def bind(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(listing, "run", self.list_names)
        monkeypatch.setattr(reading, "run", self.read)


@pytest.mark.parametrize(
    ("preferred", "available", "selected"),
    [
        (None, ("alpha", "beta"), "alpha"),
        ("", ("alpha", "beta"), "alpha"),
        ("beta", ("alpha", "beta"), "beta"),
        ("unlisted", ("alpha", "beta"), "unlisted"),
        ("explicit", (), "explicit"),
        ("  ", ("alpha",), "  "),
    ],
)
def test_run_preserves_source_selection_and_child_definition(
    preferred: str | None,
    available: tuple[str, ...],
    selected: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    definition = ScenarioDefinition(
        scene=SceneDefinition(location=f"Location for {selected}", zones={"room": ["actor"]}),
        narrator_directives="Keep authored directions.",
        scenario_name="authored name differs from the filename",
        character_preset_ids={"actor": "preset"},
    )
    children = Children(FileStore(tmp_path), available, {selected: definition})
    children.bind(monkeypatch)
    initial = Input(preferred)

    result = run(initial, assets=children.assets)

    assert result == Output(available, selected, definition)
    assert result.definition is definition
    assert result.available is available
    assert initial == Input(preferred)
    assert children.events == ["discover", f"read:{selected}"]
    assert not (tmp_path / "scenarios").exists()


@pytest.mark.parametrize("preferred", [None, ""])
def test_no_implicit_default_fails_before_reading(
    preferred: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    children = Children(FileStore(tmp_path), (), {})
    children.bind(monkeypatch)

    with pytest.raises(LookupError, match="^No default scenario available\\.$"):
        run(Input(preferred), assets=children.assets)

    assert children.events == ["discover"]


@pytest.mark.parametrize(
    "error",
    [FileNotFoundError("missing builtin"), ValueError("invalid authored definition")],
)
def test_reader_failure_is_propagated_without_fallback(
    error: Exception, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    children = Children(FileStore(tmp_path), ("alpha",), {}, reading_error=error)
    children.bind(monkeypatch)

    with pytest.raises(type(error)) as caught:
        run(Input("unlisted"), assets=children.assets)

    assert caught.value is error
    assert children.events == ["discover", "read:unlisted"]


def test_discovery_failure_prevents_even_explicit_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = OSError("assets unavailable")
    children = Children(FileStore(tmp_path), (), {}, discovery_error=error)
    children.bind(monkeypatch)

    with pytest.raises(OSError) as caught:
        run(Input("explicit"), assets=children.assets)

    assert caught.value is error
    assert children.events == ["discover"]


def test_select_requires_completed_discovery_even_for_explicit_name() -> None:
    pipe = Pipe.get(Input("explicit"))

    with pytest.raises(RuntimeError, match="select_name requires available"):
        pipe.select_name(preferred="explicit")

    assert pipe.container.selected_name is None


def test_empty_first_discovered_name_does_not_fabricate_selection() -> None:
    pipe = Pipe.get(Input(None))
    pipe.container.available = ("", "beta")

    with pytest.raises(LookupError, match="No default scenario available"):
        pipe.select_name(preferred=None)

    assert pipe.container.selected_name is None


@pytest.mark.parametrize("missing", ["available", "selected_name", "definition"])
def test_materialize_requires_every_completed_stage(
    missing: Literal["available", "selected_name", "definition"],
) -> None:
    pipe = Pipe()
    pipe.container.available = None if missing == "available" else ()
    pipe.container.selected_name = None if missing == "selected_name" else "explicit"
    pipe.container.definition = None if missing == "definition" else ScenarioDefinition()

    with pytest.raises(RuntimeError, match="materialize requires"):
        pipe.materialize()


def test_valid_mid_pipeline_selection_and_materialization_preserve_container() -> None:
    initial = Input("beta")
    pipe = Pipe.get(initial)
    definition = ScenarioDefinition(scene=SceneDefinition(location="Harbor"))
    pipe.container.available = ("alpha", "beta")

    assert pipe.select_name(preferred=initial.name) is pipe
    pipe.container.definition = definition
    first = pipe.materialize()
    second = pipe.materialize()

    assert first == second == Output(("alpha", "beta"), "beta", definition)
    assert first is not second
    assert first.definition is second.definition is definition
    assert pipe.container.input is initial
    assert pipe.container.available == ("alpha", "beta")
    assert pipe.container.selected_name == "beta"
    assert pipe.container.definition is definition


def test_read_requires_selection_before_calling_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    children = Children(FileStore(tmp_path), (), {})
    children.bind(monkeypatch)

    with pytest.raises(RuntimeError, match="read_selected requires a selected"):
        Pipe().read_selected(assets=children.assets)

    assert children.events == []
