"""Typed rehearsals of real read -> decode runs, not tests of implemented scenario I/O."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Self

import pytest

from backend_logic.catalog.scenarios.contracts import ScenarioDefinition, SceneDefinition
from backend_logic.catalog.scenarios.decode.container import Container as DecodeContainer
from backend_logic.catalog.scenarios.decode.contracts import Input as DecodeInput
from backend_logic.catalog.scenarios.decode.contracts import Output as DecodeOutput
from backend_logic.catalog.scenarios.decode.pipeline import Pipe as DecodePipe
from backend_logic.catalog.scenarios.read.container import Container as ReadContainer
from backend_logic.catalog.scenarios.read.contracts import Input as ReadInput
from backend_logic.catalog.scenarios.read.contracts import Output as ReadOutput
from backend_logic.catalog.scenarios.read.pipeline import Pipe as ReadPipe
from backend_logic.catalog.scenarios.read.run import run
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

type Event = Literal[
    "read.validate_name",
    "read.resolve_path",
    "read.read_document",
    "decode.require_object",
    "decode.decode_authored_fields",
    "decode.materialize",
    "read.materialize",
]


@dataclass
class Trace:
    events: list[Event] = field(default_factory=list)


@dataclass
class DecoderFixture:
    expected: DecodeInput
    output: DecodeOutput
    reject: bool


@dataclass
class ReadSimulation(ReadContainer):
    fixture: DecodeInput | None = None
    observed_lock: asyncio.Lock | None = None
    expected_root: Path | None = None
    prepared: asyncio.Event | None = None
    trace: Trace = field(default_factory=Trace)


@dataclass
class DecodeSimulation(DecodeContainer):
    fixture: DecoderFixture | None = None
    trace: Trace = field(default_factory=Trace)


class SimulatedRead(ReadPipe):
    def __init__(self) -> None:
        self.container: ReadSimulation = ReadSimulation()

    def validate_name(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("read fixture requires input")
        self.container.trace.events.append("read.validate_name")
        return self

    def resolve_path(self, *, directory: str, suffix: str) -> Self:
        if self.container.input is None:
            raise RuntimeError("read fixture requires input")
        self.container.relative_path = f"{directory}/{self.container.input.name}{suffix}"
        self.container.trace.events.append("read.resolve_path")
        if self.container.prepared is not None:
            self.container.prepared.set()
        return self

    def read_document(self, *, store: FileStore) -> Self:
        if self.container.input is None or self.container.fixture is None:
            raise RuntimeError("read fixture requires input and a document")
        if self.container.observed_lock is None or not self.container.observed_lock.locked():
            raise AssertionError("real read run must acquire its shared scenario lock")
        if store.root != self.container.expected_root:
            raise AssertionError("run passed a different store")
        expected_path = f"scenarios/{self.container.input.name}.json"
        if self.container.relative_path != expected_path:
            raise AssertionError("run changed the declared directory, suffix or scenario identity")
        self.container.document = self.container.fixture
        self.container.trace.events.append("read.read_document")
        return self

    # decode_definition is deliberately inherited: it calls the REAL decode.run.
    def materialize(self) -> ReadOutput:
        if self.container.definition is None:
            raise RuntimeError("read materialization requires the child's actual output")
        self.container.trace.events.append("read.materialize")
        return ReadOutput(definition=self.container.definition)


class SimulatedDecode(DecodePipe):
    def __init__(self) -> None:
        self.container: DecodeSimulation = DecodeSimulation()

    def require_object(self) -> Self:
        if self.container.input is None or self.container.fixture is None:
            raise RuntimeError("decoder fixture requires input and its expected mapping")
        if self.container.input != self.container.fixture.expected:
            raise AssertionError("parent passed a different document to the real child run")
        document = self.container.input.document
        if not isinstance(document, dict):
            raise AssertionError("this positive fixture requires a JSON object")
        self.container.object_fields = document
        self.container.trace.events.append("decode.require_object")
        return self

    def decode_authored_fields(self) -> Self:
        if self.container.object_fields is None or self.container.fixture is None:
            raise RuntimeError("decoder fixture requires the previous stage's object")
        self.container.trace.events.append("decode.decode_authored_fields")
        if self.container.fixture.reject:
            raise ValueError("synthetic authored-field rejection")
        self.container.definition = self.container.fixture.output.definition
        return self

    def materialize(self) -> DecodeOutput:
        if self.container.definition is None:
            raise RuntimeError("decoder materialization requires a produced definition")
        self.container.trace.events.append("decode.materialize")
        return DecodeOutput(definition=self.container.definition)


@dataclass
class Rehearsal:
    initial: ReadInput
    reader: SimulatedRead
    decoder: SimulatedDecode
    store: FileStore
    locks: LockRegistry
    trace: Trace
    expected: ScenarioDefinition


def prepare_rehearsal(
    name: str, root: Path, monkeypatch: pytest.MonkeyPatch, *, reject: bool = False
) -> Rehearsal:
    initial = ReadInput(name=name)
    location = f"Local de {name}"
    document = DecodeInput(document={"scene": {"location": location}})
    expected = ScenarioDefinition(scene=SceneDefinition(location=location))
    trace = Trace()
    locks = LockRegistry()
    reader = SimulatedRead.get(initial)
    reader.container.fixture = document
    reader.container.expected_root = root
    reader.container.observed_lock = locks.named("scenario", name)
    reader.container.prepared = asyncio.Event()
    reader.container.trace = trace
    decoder = SimulatedDecode.get(document)
    decoder.container.fixture = DecoderFixture(document, DecodeOutput(expected), reject)
    decoder.container.trace = trace
    expected_input = deepcopy(initial)

    def read_factory(value: ReadInput) -> ReadPipe:
        if value != expected_input:
            raise AssertionError("public run changed its input")
        return reader

    def decode_factory(value: DecodeInput) -> DecodePipe:
        if value != reader.container.document:
            raise AssertionError("child did not receive the document read by its parent")
        decoder.container.input = value
        return decoder

    monkeypatch.setattr(ReadPipe, "get", staticmethod(read_factory))
    monkeypatch.setattr(DecodePipe, "get", staticmethod(decode_factory))
    return Rehearsal(initial, reader, decoder, FileStore(root), locks, trace, expected)


@pytest.mark.parametrize("name", ["arco-um", "arco-dois"])
async def test_real_parent_and_child_runs_transfer_coherent_data(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = prepare_rehearsal(name, tmp_path, monkeypatch)
    initial_before = deepcopy(case.initial)
    document_before = deepcopy(case.reader.container.fixture)
    expected_before = deepcopy(case.expected)

    result = await run(case.initial, store=case.store, locks=case.locks)

    assert result.definition == expected_before
    assert result.definition.scene == SceneDefinition(location=f"Local de {name}")
    assert case.initial == initial_before
    assert case.reader.container.input == initial_before
    assert case.reader.container.document == document_before
    assert case.decoder.container.input == document_before
    assert case.expected == expected_before
    assert case.trace.events == [
        "read.validate_name",
        "read.resolve_path",
        "read.read_document",
        "decode.require_object",
        "decode.decode_authored_fields",
        "decode.materialize",
        "read.materialize",
    ]
    assert not case.locks.named("scenario", name).locked()
    assert not (tmp_path / "scenarios").exists()


async def test_child_rejection_aborts_parent_materialization_and_releases_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = prepare_rehearsal("rejeitado", tmp_path, monkeypatch, reject=True)

    with pytest.raises(ValueError, match="synthetic authored-field rejection"):
        await run(case.initial, store=case.store, locks=case.locks)

    assert case.trace.events[-1] == "decode.decode_authored_fields"
    assert "decode.materialize" not in case.trace.events
    assert "read.materialize" not in case.trace.events
    assert case.reader.container.definition is None
    assert not case.locks.named("scenario", case.initial.name).locked()
    assert not (tmp_path / "scenarios").exists()


async def test_waiting_read_cancellation_does_not_enter_the_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = prepare_rehearsal("aguardando", tmp_path, monkeypatch)
    prepared = case.reader.container.prepared
    assert prepared is not None
    lock = case.locks.named("scenario", case.initial.name)

    async with lock:
        task = asyncio.create_task(run(case.initial, store=case.store, locks=case.locks))
        try:
            await asyncio.wait_for(prepared.wait(), timeout=1)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert lock.locked()

    assert case.trace.events == ["read.validate_name", "read.resolve_path"]
    assert case.reader.container.document is None
    assert case.decoder.container.definition is None
    assert not lock.locked()
