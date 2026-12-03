"""Rehearse real save -> local encoder wiring and publication outcomes without writing files."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Self

import pytest

from backend_logic.catalog.scenarios.contracts import ScenarioDefinition, SceneDefinition
from backend_logic.catalog.scenarios.save.container import Container as SaveContainer
from backend_logic.catalog.scenarios.save.contracts import Input, Output
from backend_logic.catalog.scenarios.save.encode.container import Container as EncodeContainer
from backend_logic.catalog.scenarios.save.encode.contracts import Output as Encoded
from backend_logic.catalog.scenarios.save.encode.pipeline import Pipe as EncodePipe
from backend_logic.catalog.scenarios.save.pipeline import Pipe as SavePipe
from backend_logic.catalog.scenarios.save.run import run
from backend_logic.storage.files import (
    AtomicWriteError,
    FileStore,
    JsonValue,
    PublicationStatus,
    WriteReceipt,
)
from backend_logic.storage.locks import LockRegistry

type Failure = Literal["none", "before_publish", "after_publish"]
type Event = Literal["validate", "links", "path", "encode", "encoded", "commit", "output"]


@dataclass
class Trace:
    events: list[Event] = field(default_factory=list)
    published_documents: list[dict[str, JsonValue]] = field(default_factory=list)


@dataclass
class Case:
    input: Input
    document: dict[str, JsonValue]
    root: Path
    lock: asyncio.Lock
    failure: Failure
    trace: Trace


@dataclass
class SaveSimulation(SaveContainer):
    case: Case | None = None


@dataclass
class EncodeSimulation(EncodeContainer):
    case: Case | None = None


class SimulatedSave(SavePipe):
    def __init__(self) -> None:
        self.container: SaveSimulation = SaveSimulation()

    def validate_name(self) -> Self:
        if self.container.case is None or self.container.input is None:
            raise RuntimeError("save fixture requires input and case")
        if self.container.input != self.container.case.input:
            raise AssertionError("save run changed its input")
        self.container.case.trace.events.append("validate")
        return self

    def validate_preset_links(self) -> Self:
        if self.container.case is None:
            raise RuntimeError("save fixture requires case")
        self.container.case.trace.events.append("links")
        return self

    def resolve_path(self, *, directory: str, suffix: str) -> Self:
        if self.container.input is None or self.container.case is None:
            raise RuntimeError("save fixture requires input and case")
        self.container.relative_path = f"{directory}/{self.container.input.name}{suffix}"
        self.container.case.trace.events.append("path")
        return self

    # The real encode_definition method calls the real save.encode.run.
    def commit(self, *, store: FileStore) -> Self:
        case = self.container.case
        if case is None or self.container.document is None or self.container.relative_path is None:
            raise RuntimeError("publication fixture requires case/path/encoded document")
        if not case.lock.locked():
            raise AssertionError("publication must hold the real named lock")
        if (
            store.root != case.root
            or self.container.relative_path != f"scenarios/{case.input.name}.json"
        ):
            raise AssertionError("publication targeted a different store or document")
        if self.container.document != case.document:
            raise AssertionError("publication did not receive the encoder's declared document")
        case.trace.events.append("commit")
        path = store.root / self.container.relative_path
        if case.failure == "before_publish":
            receipt = WriteReceipt(path, PublicationStatus.NOT_PUBLISHED, None)
            self.container.receipt = receipt
            raise AtomicWriteError(receipt, "synthetic_before_replace")
        case.trace.published_documents.append(deepcopy(self.container.document))
        if case.failure == "after_publish":
            receipt = WriteReceipt(path, PublicationStatus.PUBLISHED_NOT_DURABLE, None)
            self.container.receipt = receipt
            raise AtomicWriteError(receipt, "synthetic_after_replace")
        self.container.receipt = WriteReceipt(path, PublicationStatus.DURABLE, None)
        return self

    def materialize(self) -> Output:
        if (
            self.container.case is None
            or self.container.input is None
            or self.container.receipt is None
        ):
            raise RuntimeError("publication output requires input/case/receipt")
        self.container.case.trace.events.append("output")
        return Output(self.container.input.name, self.container.receipt.status)


class SimulatedEncode(EncodePipe):
    def __init__(self) -> None:
        self.container: EncodeSimulation = EncodeSimulation()

    def encode_authored_fields(self, *, omit_none: bool) -> Self:
        case = self.container.case
        if case is None or self.container.input is None:
            raise RuntimeError("encoder fixture requires case/input")
        if self.container.input != case.input.definition or not omit_none:
            raise AssertionError("encoder received different authoring data or omit-none policy")
        case.trace.events.append("encode")
        self.container.document = deepcopy(case.document)
        return self

    def materialize(self) -> Encoded:
        if self.container.case is None or self.container.document is None:
            raise RuntimeError("encoder fixture requires case/completed document")
        self.container.case.trace.events.append("encoded")
        return Encoded(self.container.document)


@dataclass
class Rehearsal:
    case: Case
    pipe: SimulatedSave
    store: FileStore
    locks: LockRegistry


def prepare(
    name: str, root: Path, monkeypatch: pytest.MonkeyPatch, *, failure: Failure = "none"
) -> Rehearsal:
    location = f"Local de {name}"
    preset = f"preset-{name}"
    initial = Input(
        name,
        ScenarioDefinition(
            scene=SceneDefinition(location=location), character_preset_ids={"C1": preset}
        ),
    )
    document: dict[str, JsonValue] = {
        "scene": {
            "location": location,
            "time_of_day": "",
            "present_characters": [],
            "physical_facts": {},
            "zones": {},
            "positions": {},
        },
        "character_preset_ids": {"C1": preset},
    }
    locks = LockRegistry()
    case = Case(deepcopy(initial), document, root, locks.named("scenario", name), failure, Trace())
    saver = SimulatedSave.get(initial)
    saver.container.case = case
    encoder = SimulatedEncode.get(initial.definition)
    encoder.container.case = case

    def save_factory(value: Input) -> SavePipe:
        if value != case.input:
            raise AssertionError("save input changed")
        saver.container.input = value
        return saver

    def encode_factory(value: ScenarioDefinition) -> EncodePipe:
        if value != case.input.definition:
            raise AssertionError("parent did not pass its authoring definition to the child")
        encoder.container.input = value
        return encoder

    monkeypatch.setattr(SavePipe, "get", staticmethod(save_factory))
    monkeypatch.setattr(EncodePipe, "get", staticmethod(encode_factory))
    return Rehearsal(case, saver, FileStore(root), locks)


@pytest.mark.parametrize("name", ["primeiro", "segundo"])
async def test_real_save_and_encoder_runs_preserve_data_and_publication_status(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rehearsal = prepare(name, tmp_path, monkeypatch)
    case = rehearsal.case
    before = deepcopy(case.input)

    result = await run(case.input, store=rehearsal.store, locks=rehearsal.locks)

    assert result == Output(name=name, publication=PublicationStatus.DURABLE)
    assert case.input == before
    assert rehearsal.pipe.container.document == case.document
    assert case.trace.published_documents == [case.document]
    assert case.trace.events == [
        "validate",
        "links",
        "path",
        "encode",
        "encoded",
        "commit",
        "output",
    ]
    assert not case.lock.locked()
    assert not (tmp_path / "scenarios").exists()


@pytest.mark.parametrize("failure", ["before_publish", "after_publish"])
async def test_publication_error_retains_receipt_and_never_repeats_commit(
    failure: Failure, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rehearsal = prepare("falha", tmp_path, monkeypatch, failure=failure)
    case = rehearsal.case

    with pytest.raises(AtomicWriteError) as caught:
        await run(case.input, store=rehearsal.store, locks=rehearsal.locks)

    receipt = caught.value.receipt
    assert receipt == rehearsal.pipe.container.receipt
    assert receipt.status is (
        PublicationStatus.NOT_PUBLISHED
        if failure == "before_publish"
        else PublicationStatus.PUBLISHED_NOT_DURABLE
    )
    assert case.trace.published_documents == (
        [] if failure == "before_publish" else [case.document]
    )
    assert case.trace.events.count("commit") == 1
    assert "output" not in case.trace.events
    assert not case.lock.locked()
    assert not (tmp_path / "scenarios").exists()
