"""Rehearse defaults -> names and defaults -> builtin reader -> decoder through real runs."""

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Self

import pytest

from backend_logic.catalog.scenarios.builtin.read.container import Container as ReadContainer
from backend_logic.catalog.scenarios.builtin.read.contracts import Input as ReadInput
from backend_logic.catalog.scenarios.builtin.read.contracts import Output as ReadOutput
from backend_logic.catalog.scenarios.builtin.read.pipeline import Pipe as ReadPipe
from backend_logic.catalog.scenarios.contracts import ScenarioDefinition, SceneDefinition
from backend_logic.catalog.scenarios.decode.container import Container as DecodeContainer
from backend_logic.catalog.scenarios.decode.contracts import Input as DecodeInput
from backend_logic.catalog.scenarios.decode.contracts import Output as DecodeOutput
from backend_logic.catalog.scenarios.decode.pipeline import Pipe as DecodePipe
from backend_logic.catalog.scenarios.defaults.container import Container as DefaultsContainer
from backend_logic.catalog.scenarios.defaults.contracts import Input, Output
from backend_logic.catalog.scenarios.defaults.names.container import Container as NamesContainer
from backend_logic.catalog.scenarios.defaults.names.contracts import Input as NamesInput
from backend_logic.catalog.scenarios.defaults.names.contracts import Output as NamesOutput
from backend_logic.catalog.scenarios.defaults.names.pipeline import Pipe as NamesPipe
from backend_logic.catalog.scenarios.defaults.pipeline import Pipe as DefaultsPipe
from backend_logic.catalog.scenarios.defaults.run import run
from backend_logic.storage.files import FileStore

type Event = Literal[
    "names.path",
    "names.read",
    "names.select",
    "names.sort",
    "names.output",
    "defaults.select",
    "builtin.validate",
    "builtin.path",
    "builtin.read",
    "decode.object",
    "decode.fields",
    "decode.output",
    "builtin.output",
    "defaults.output",
]


@dataclass
class Selected:
    name: str
    document: DecodeInput
    definition: ScenarioDefinition


@dataclass
class MissingBuiltin:
    name: str


@dataclass
class Case:
    preferred: str | None
    root: Path
    available: tuple[str, ...]
    selected: Selected | MissingBuiltin | None
    events: list[Event] = field(default_factory=list)


@dataclass
class DefaultsSimulation(DefaultsContainer):
    case: Case | None = None


@dataclass
class NamesSimulation(NamesContainer):
    case: Case | None = None


@dataclass
class ReadSimulation(ReadContainer):
    case: Case | None = None


@dataclass
class DecodeSimulation(DecodeContainer):
    case: Case | None = None


class SimulatedDefaults(DefaultsPipe):
    def __init__(self) -> None:
        self.container: DefaultsSimulation = DefaultsSimulation()

    # list_names/read_selected are inherited and call the REAL child runs.
    def select_name(self, *, preferred: str | None) -> Self:
        case = self.container.case
        if case is None or self.container.available is None:
            raise RuntimeError("selection fixture requires case and child names")
        if self.container.available != case.available or preferred != case.preferred:
            raise AssertionError("selection received different names or caller preference")
        case.events.append("defaults.select")
        if case.selected is None:
            raise LookupError("synthetic missing builtin")
        self.container.selected_name = case.selected.name
        return self

    def materialize(self) -> Output:
        if self.container.case is None or self.container.available is None:
            raise RuntimeError("defaults fixture requires case and discovery result")
        if self.container.selected_name is None or self.container.definition is None:
            raise RuntimeError("defaults output requires selection and actual child definition")
        self.container.case.events.append("defaults.output")
        return Output(
            self.container.available, self.container.selected_name, self.container.definition
        )


class SimulatedNames(NamesPipe):
    def __init__(self) -> None:
        self.container: NamesSimulation = NamesSimulation()

    def resolve_directory(self, *, relative: str) -> Self:
        if self.container.case is None or self.container.input is None:
            raise RuntimeError("names fixture requires case/input")
        if self.container.input.assets_root != self.container.case.root or relative != "scenarios":
            raise AssertionError("names run received a different root or directory")
        self.container.directory = self.container.input.assets_root / relative
        self.container.case.events.append("names.path")
        return self

    def read_entries(self) -> Self:
        if self.container.case is None or self.container.directory is None:
            raise RuntimeError("names read requires its prepared directory")
        self.container.entries = tuple(
            self.container.directory / f"{name}.json" for name in self.container.case.available
        )
        self.container.case.events.append("names.read")
        return self

    def select_names(self, *, suffix: str) -> Self:
        if self.container.case is None or self.container.entries is None:
            raise RuntimeError("name selection requires its preceding read")
        if suffix != ".json":
            raise AssertionError("names run changed its supported source suffix")
        self.container.names = self.container.case.available
        self.container.case.events.append("names.select")
        return self

    def sort_names(self) -> Self:
        if self.container.case is None or self.container.names is None:
            raise RuntimeError("sorting fixture requires selected names")
        self.container.case.events.append("names.sort")
        return self

    def materialize(self) -> NamesOutput:
        if self.container.case is None or self.container.names is None:
            raise RuntimeError("names output requires completed names")
        self.container.case.events.append("names.output")
        return NamesOutput(self.container.names)


class SimulatedRead(ReadPipe):
    def __init__(self) -> None:
        self.container: ReadSimulation = ReadSimulation()

    def validate_name(self) -> Self:
        case = self.container.case
        if case is None or case.selected is None or self.container.input is None:
            raise RuntimeError("builtin fixture requires a selected input")
        if self.container.input.name != case.selected.name:
            raise AssertionError("defaults passed a different selected name")
        case.events.append("builtin.validate")
        return self

    def resolve_path(self, *, directory: str, suffix: str) -> Self:
        if self.container.case is None or self.container.input is None:
            raise RuntimeError("builtin path requires case/input")
        self.container.relative_path = f"{directory}/{self.container.input.name}{suffix}"
        self.container.case.events.append("builtin.path")
        return self

    def read_document(self, *, assets: FileStore) -> Self:
        case = self.container.case
        if case is None or case.selected is None:
            raise RuntimeError("builtin read requires a selected fixture")
        if (
            assets.root != case.root
            or self.container.relative_path != f"scenarios/{case.selected.name}.json"
        ):
            raise AssertionError("builtin reader received a different asset root/path")
        case.events.append("builtin.read")
        if isinstance(case.selected, MissingBuiltin):
            raise FileNotFoundError("synthetic builtin absent")
        self.container.document = deepcopy(case.selected.document)
        return self

    # decode_definition is the REAL builtin reader -> decoder wiring.
    def materialize(self) -> ReadOutput:
        if self.container.case is None or self.container.definition is None:
            raise RuntimeError("builtin output requires the decoder's result")
        self.container.case.events.append("builtin.output")
        return ReadOutput(self.container.definition)


class SimulatedDecode(DecodePipe):
    def __init__(self) -> None:
        self.container: DecodeSimulation = DecodeSimulation()

    def require_object(self) -> Self:
        case = self.container.case
        if case is None or not isinstance(case.selected, Selected) or self.container.input is None:
            raise RuntimeError("decoder fixture requires selected document/input")
        if self.container.input != case.selected.document:
            raise AssertionError("builtin reader passed a different document")
        document = self.container.input.document
        if not isinstance(document, dict):
            raise AssertionError("fixture must be a JSON object")
        self.container.object_fields = document
        case.events.append("decode.object")
        return self

    def decode_authored_fields(self) -> Self:
        case = self.container.case
        if (
            case is None
            or not isinstance(case.selected, Selected)
            or self.container.object_fields is None
        ):
            raise RuntimeError("decoder fixture requires the preceding object stage")
        self.container.definition = deepcopy(case.selected.definition)
        case.events.append("decode.fields")
        return self

    def materialize(self) -> DecodeOutput:
        if self.container.case is None or self.container.definition is None:
            raise RuntimeError("decoder output requires a produced definition")
        self.container.case.events.append("decode.output")
        return DecodeOutput(self.container.definition)


def bind(case: Case, monkeypatch: pytest.MonkeyPatch) -> None:
    def defaults_factory(value: Input) -> DefaultsPipe:
        if value.name != case.preferred:
            raise AssertionError("public defaults input changed")
        pipe = SimulatedDefaults()
        pipe.container.input = value
        pipe.container.case = case
        return pipe

    def names_factory(value: NamesInput) -> NamesPipe:
        pipe = SimulatedNames()
        pipe.container.input = value
        pipe.container.case = case
        return pipe

    def read_factory(value: ReadInput) -> ReadPipe:
        pipe = SimulatedRead()
        pipe.container.input = value
        pipe.container.case = case
        return pipe

    def decode_factory(value: DecodeInput) -> DecodePipe:
        pipe = SimulatedDecode()
        pipe.container.input = value
        pipe.container.case = case
        return pipe

    monkeypatch.setattr(DefaultsPipe, "get", staticmethod(defaults_factory))
    monkeypatch.setattr(NamesPipe, "get", staticmethod(names_factory))
    monkeypatch.setattr(ReadPipe, "get", staticmethod(read_factory))
    monkeypatch.setattr(DecodePipe, "get", staticmethod(decode_factory))


@pytest.mark.parametrize(
    ("preferred", "selected"),
    [(None, "alpha"), ("", "alpha"), ("beta", "beta"), ("gamma", "gamma")],
)
def test_real_default_and_three_child_runs_preserve_selection_and_data(
    preferred: str | None, selected: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    location = f"Local de {selected}"
    fixture = Selected(
        selected,
        DecodeInput(document={"scene": {"location": location}}),
        ScenarioDefinition(scene=SceneDefinition(location=location)),
    )
    case = Case(preferred, tmp_path, ("alpha", "beta"), fixture)
    before = deepcopy(fixture)
    bind(case, monkeypatch)
    initial = Input(preferred)

    result = run(initial, assets=FileStore(tmp_path))

    assert result == Output(("alpha", "beta"), selected, before.definition)
    assert fixture == before
    assert initial == Input(preferred)
    assert case.events == [
        "names.path",
        "names.read",
        "names.select",
        "names.sort",
        "names.output",
        "defaults.select",
        "builtin.validate",
        "builtin.path",
        "builtin.read",
        "decode.object",
        "decode.fields",
        "decode.output",
        "builtin.output",
        "defaults.output",
    ]
    assert not (tmp_path / "scenarios").exists()


@pytest.mark.parametrize(("preferred", "available"), [(None, ()), ("", ())])
def test_missing_selection_stops_before_any_builtin_read(
    preferred: str | None,
    available: tuple[str, ...],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = Case(preferred, tmp_path, available, None)
    bind(case, monkeypatch)

    with pytest.raises(LookupError, match="synthetic missing builtin"):
        run(Input(preferred), assets=FileStore(tmp_path))

    assert case.events[-1] == "defaults.select"
    assert "builtin.read" not in case.events
    assert "defaults.output" not in case.events
    assert not (tmp_path / "scenarios").exists()


def test_explicit_missing_name_reaches_the_reader_without_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = Case("missing", tmp_path, ("alpha",), MissingBuiltin("missing"))
    bind(case, monkeypatch)

    with pytest.raises(FileNotFoundError, match="synthetic builtin absent"):
        run(Input("missing"), assets=FileStore(tmp_path))

    assert case.events.count("builtin.read") == 1
    assert case.events[-1] == "builtin.read"
    assert "decode.object" not in case.events
    assert "defaults.output" not in case.events
    assert not (tmp_path / "scenarios").exists()
