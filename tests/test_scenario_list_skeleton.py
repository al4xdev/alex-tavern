"""Actual listing behavior plus retained package/segment composition rehearsals."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Self

import pytest

from backend_logic.catalog.scenarios.list.container import Container
from backend_logic.catalog.scenarios.list.contracts import Input, Output
from backend_logic.catalog.scenarios.list.pipeline import Pipe
from backend_logic.catalog.scenarios.list.run import run

type Call = (
    tuple[Literal["resolve_directory", "select_names"], str]
    | tuple[Literal["prepare_directory"], int]
    | tuple[Literal["read_entries", "sort_names", "materialize"], None]
)


@dataclass
class RecordingContainer(Container):
    calls: list[Call] = field(default_factory=list)


class RecordingFake(Pipe):
    """Explicit test double; fixture paths/names below are not production discovery."""

    def __init__(self) -> None:
        self.container: RecordingContainer = RecordingContainer()

    def resolve_directory(self, *, relative: str) -> Self:
        self.container.calls.append(("resolve_directory", relative))
        if self.container.input is None:
            raise RuntimeError("fixture requires input")
        self.container.directory = self.container.input.data_root / relative
        return self

    def prepare_directory(self, *, mode: int) -> Self:
        self.container.calls.append(("prepare_directory", mode))
        return self

    def read_entries(self) -> Self:
        self.container.calls.append(("read_entries", None))
        if self.container.directory is None:
            raise RuntimeError("fixture requires directory")
        self.container.entries = (self.container.directory / "example.json",)
        return self

    def select_names(self, *, suffix: str) -> Self:
        self.container.calls.append(("select_names", suffix))
        if self.container.entries is None:
            raise RuntimeError("fixture requires entries")
        self.container.names = ("example",)
        return self

    def sort_names(self) -> Self:
        self.container.calls.append(("sort_names", None))
        if self.container.names is None:
            raise RuntimeError("fixture requires names")
        return self

    def materialize(self) -> Output:
        self.container.calls.append(("materialize", None))
        if self.container.names is None:
            raise RuntimeError("fixture requires names")
        return Output(names=self.container.names)


def test_public_package_keeps_factory_contract_and_lists_real_temporary_entries(
    tmp_path: Path,
) -> None:
    initial = Input(data_root=tmp_path)
    empty_pipe = Pipe()
    assert empty_pipe.container == Container()
    assert Pipe.get(initial).container.input is initial
    assert run(initial) == Output(names=())
    directory = tmp_path / "scenarios"
    assert directory.is_dir()
    (directory / "zeta.json").write_text("not parsed by discovery", encoding="utf-8")
    (directory / "alpha.json").write_text("{}", encoding="utf-8")
    (directory / "ignored.txt").write_text("{}", encoding="utf-8")
    assert run(initial) == Output(names=("alpha", "zeta"))


def test_real_run_composes_the_declared_contract_with_a_fake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    initial = Input(data_root=tmp_path)
    fake = RecordingFake.get(initial)
    received: list[Input] = []

    def factory(value: Input) -> Pipe:
        received.append(value)
        return fake

    monkeypatch.setattr(Pipe, "get", staticmethod(factory))
    result = run(initial)
    assert received == [initial]
    assert result == Output(names=("example",))
    assert fake.container.calls == [
        ("resolve_directory", "scenarios"),
        ("prepare_directory", 0o700),
        ("read_entries", None),
        ("select_names", ".json"),
        ("sort_names", None),
        ("materialize", None),
    ]
    assert not (tmp_path / "scenarios").exists()


def test_middle_segment_uses_an_explicit_post_read_fixture(tmp_path: Path) -> None:
    fake = RecordingFake.get(Input(data_root=tmp_path))
    fake.container.directory = tmp_path / "scenarios"
    fake.container.entries = (fake.container.directory / "example.json",)

    result = fake.select_names(suffix=".json").sort_names().materialize()

    assert result.names == ("example",)
    assert fake.container.calls == [
        ("select_names", ".json"),
        ("sort_names", None),
        ("materialize", None),
    ]
    assert not fake.container.directory.exists()
