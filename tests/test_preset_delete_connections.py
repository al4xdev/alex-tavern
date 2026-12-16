"""Real delete/name/record compositions, reusing the already-declared typed read fixtures."""

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Self

import pytest
from test_preset_read_connections import Absent, Case, Fixture, available, prepare

from backend_logic.catalog.presets.contracts import PresetName
from backend_logic.catalog.presets.delete.container import Container
from backend_logic.catalog.presets.delete.contracts import Input, Output
from backend_logic.catalog.presets.delete.pipeline import Pipe
from backend_logic.catalog.presets.delete.run import run
from backend_logic.catalog.presets.errors import PresetConflictError
from backend_logic.storage.files import FileStore

type Event = Literal["builtin_check", "absent", "revision", "remove", "output"]


@dataclass
class Simulation(Container):
    case: Case | None = None
    calls: list[Event] = field(default_factory=list)


class SimulatedDelete(Pipe):
    def __init__(self) -> None:
        self.container: Simulation = Simulation()

    # Name admission and both source reads inherit the real child run connections.
    def reject_builtin(self) -> Self:
        if self.container.builtin_read is None:
            raise RuntimeError("builtin check requires completed source read")
        self.container.calls.append("builtin_check")
        if self.container.builtin_read.record is not None:
            raise PresetConflictError("builtin_character", "synthetic immutable builtin")
        self.container.builtin_absent = True
        return self

    def mark_absent(self) -> Self:
        if self.container.current_read is None or self.container.current_read.record is not None:
            raise RuntimeError("absence marker requires a completed absent user read")
        self.container.calls.append("absent")
        self.container.removed = False
        return self

    def admit_revision(self) -> Self:
        if self.container.input is None or self.container.current_read is None:
            raise RuntimeError("revision admission requires input and completed current read")
        record = self.container.current_read.record
        if record is None:
            raise RuntimeError("revision admission requires an actual current record")
        self.container.calls.append("revision")
        if self.container.input.expected_revision != record.revision:
            raise PresetConflictError("revision_conflict", "synthetic stale revision")
        self.container.revision_admitted = True
        return self

    def remove_document(self, *, store: FileStore) -> Self:
        case = self.container.case
        if case is None or self.container.name is None:
            raise RuntimeError("removal fixture requires case/name")
        if (
            self.container.builtin_absent is not True
            or self.container.revision_admitted is not True
        ):
            raise AssertionError("mutation bypassed immutable-source or revision admission")
        if not case.locks.named("preset", case.name).locked():
            raise AssertionError("mutation must hold the same normalized-identity lock as reads")
        if store.root != case.store.root:
            raise AssertionError("deletion must target the user store, never assets")
        self.container.calls.append("remove")
        self.container.removed = True
        return self

    def materialize(self) -> Output:
        if self.container.name is None or self.container.removed is None:
            raise RuntimeError("deletion output requires a completed outcome")
        self.container.calls.append("output")
        return Output(self.container.name, self.container.removed)


@pytest.mark.parametrize("outcome", ["removed", "absent", "builtin_conflict", "stale"])
async def test_real_delete_branch_guards_immutable_sources_and_revision_before_mutation(
    outcome: Literal["removed", "absent", "builtin_conflict", "stale"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = PresetName("shared-card")
    user: Fixture = Absent("null") if outcome == "absent" else available(name, "User", 7)
    builtin: Fixture = (
        available(name, "Builtin", 1) if outcome == "builtin_conflict" else Absent("missing")
    )
    case = prepare(tmp_path, monkeypatch, user, builtin)
    initial = Input(case.initial.name, expected_revision=6 if outcome == "stale" else 7)
    before = deepcopy(initial)
    fake = SimulatedDelete()
    fake.container.case = case

    def factory(value: Input) -> Pipe:
        fake.container.input = value
        return fake

    monkeypatch.setattr(Pipe, "get", staticmethod(factory))
    if outcome in {"builtin_conflict", "stale"}:
        with pytest.raises(PresetConflictError) as caught:
            await run(initial, store=case.store, assets=case.assets, locks=case.locks)
        expected_code = (
            "builtin_character" if outcome == "builtin_conflict" else "revision_conflict"
        )
        assert caught.value.code == expected_code
        assert "remove" not in fake.container.calls
        assert "output" not in fake.container.calls
        assert fake.container.removed is None
    else:
        result = await run(initial, store=case.store, assets=case.assets, locks=case.locks)
        assert result == Output(name, removed=outcome == "removed")
        assert fake.container.calls == (
            ["builtin_check", "revision", "remove", "output"]
            if outcome == "removed"
            else ["builtin_check", "absent", "output"]
        )
    assert [value.directory for value in case.inputs] == (
        ["characters"] if outcome == "builtin_conflict" else ["characters", "presets"]
    )
    assert initial == before
    assert not case.locks.named("preset", name).locked()
    assert list(case.store.root.iterdir()) == list(case.assets.root.iterdir()) == []
