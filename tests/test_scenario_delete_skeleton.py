"""Real deletion run with typed removal outcomes; no actual files removed."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Self

import pytest

from backend_logic.catalog.scenarios.delete.container import Container
from backend_logic.catalog.scenarios.delete.contracts import Input, Output
from backend_logic.catalog.scenarios.delete.pipeline import Pipe
from backend_logic.catalog.scenarios.delete.run import run
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


@dataclass
class Fixture:
    initial: Input
    store: FileStore
    locks: LockRegistry
    outcome: Literal["removed", "missing", "io_error"]
    prepared: asyncio.Event = field(default_factory=asyncio.Event)
    calls: list[Literal["validate", "path", "remove", "output"]] = field(default_factory=list)


@dataclass
class Simulation(Container):
    fixture: Fixture | None = None


class SimulatedDelete(Pipe):
    def __init__(self) -> None:
        self.container: Simulation = Simulation()

    def validate_name(self) -> Self:
        if self.container.fixture is None or self.container.input != self.container.fixture.initial:
            raise AssertionError("validation received a different fixture input")
        self.container.fixture.calls.append("validate")
        return self

    def resolve_path(self, *, directory: str, suffix: str) -> Self:
        if self.container.input is None or self.container.fixture is None:
            raise RuntimeError("path requires initial identity")
        if (directory, suffix) != ("scenarios", ".json"):
            raise AssertionError("scenario deletion changed its confined location")
        self.container.relative_path = f"{directory}/{self.container.input.name}{suffix}"
        self.container.fixture.calls.append("path")
        self.container.fixture.prepared.set()
        return self

    def remove_document(self, *, store: FileStore) -> Self:
        fixture = self.container.fixture
        if fixture is None or self.container.relative_path is None:
            raise RuntimeError("removal requires fixture and prepared path")
        if self.container.relative_path != f"scenarios/{fixture.initial.name}.json":
            raise AssertionError("removal did not receive the prepared identity")
        if store.root != fixture.store.root:
            raise AssertionError("removal changed mutable roots")
        if not fixture.locks.named("scenario", fixture.initial.name).locked():
            raise AssertionError("removal must use the same named lock as read/save")
        fixture.calls.append("remove")
        if fixture.outcome == "io_error":
            raise PermissionError("synthetic scenario unlink refusal")
        self.container.removed = fixture.outcome == "removed"
        return self

    def materialize(self) -> Output:
        if (
            self.container.input is None
            or self.container.removed is None
            or self.container.fixture is None
        ):
            raise RuntimeError("deletion output needs an observed outcome, not an unset flag")
        self.container.fixture.calls.append("output")
        return Output(self.container.input.name, self.container.removed)


def prepare(
    root: Path, monkeypatch: pytest.MonkeyPatch, outcome: Literal["removed", "missing", "io_error"]
) -> tuple[Fixture, SimulatedDelete]:
    fixture = Fixture(Input("moon-garden"), FileStore(root), LockRegistry(), outcome)
    fake = SimulatedDelete()
    fake.container.fixture = fixture

    def factory(value: Input) -> Pipe:
        fake.container.input = value
        return fake

    monkeypatch.setattr(Pipe, "get", staticmethod(factory))
    return fixture, fake


@pytest.mark.parametrize("outcome", ["removed", "missing", "io_error"])
async def test_deletion_preserves_missing_error_and_unexecuted_distinctions(
    outcome: Literal["removed", "missing", "io_error"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture, fake = prepare(tmp_path, monkeypatch, outcome)
    before = deepcopy(fixture.initial)
    if outcome == "io_error":
        with pytest.raises(PermissionError, match="synthetic scenario"):
            await run(fixture.initial, store=fixture.store, locks=fixture.locks)
        assert fake.container.removed is None
        assert fixture.calls == ["validate", "path", "remove"]
    else:
        result = await run(fixture.initial, store=fixture.store, locks=fixture.locks)
        assert result == Output("moon-garden", outcome == "removed")
        assert fixture.calls == ["validate", "path", "remove", "output"]
    assert fixture.initial == before
    assert not fixture.locks.named("scenario", fixture.initial.name).locked()
    assert list(tmp_path.iterdir()) == []


async def test_waiting_scenario_delete_can_cancel_without_attempting_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture, fake = prepare(tmp_path, monkeypatch, "removed")
    lock = fixture.locks.named("scenario", fixture.initial.name)
    async with lock:
        task = asyncio.create_task(run(fixture.initial, store=fixture.store, locks=fixture.locks))
        try:
            await asyncio.wait_for(fixture.prepared.wait(), timeout=1)
            assert fixture.calls == ["validate", "path"]
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert lock.locked()
    assert fake.container.removed is None
    assert not lock.locked()
