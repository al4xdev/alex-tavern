"""Five real runs with source-specific rows; no whole-catalog snapshot claim."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

import pytest
from test_preset_read_connections import (
    Absent,
    Case,
    Fixture,
    SimulatedName,
    SimulatedRecord,
    available,
)

from backend_logic.catalog.presets.contracts import Origin, PresetName, PresetSummary
from backend_logic.catalog.presets.errors import PresetValidationError
from backend_logic.catalog.presets.list.contracts import Candidate
from backend_logic.catalog.presets.list.discover.container import Container as DiscoverContainer
from backend_logic.catalog.presets.list.discover.contracts import Input as DiscoverInput
from backend_logic.catalog.presets.list.discover.pipeline import Pipe as DiscoverPipe
from backend_logic.catalog.presets.list.entry.contracts import Output as EntryOutput
from backend_logic.catalog.presets.list.entry.pipeline import Pipe as EntryPipe
from backend_logic.catalog.presets.list.pipeline import Pipe as ListPipe
from backend_logic.catalog.presets.list.run import run
from backend_logic.catalog.presets.name.pipeline import Pipe as NamePipe
from backend_logic.catalog.presets.read.contracts import Input as ReadInput
from backend_logic.catalog.presets.record.read.contracts import Input as RecordInput
from backend_logic.catalog.presets.record.read.pipeline import Pipe as RecordPipe
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


@dataclass
class Harness:
    store: FileStore
    assets: FileStore
    locks: LockRegistry
    builtin_names: tuple[str, ...]
    user_names: tuple[str, ...]
    rows: dict[tuple[Origin, str], Fixture]
    admitted_names: dict[str, PresetName] = field(default_factory=dict)
    current: Case | None = None
    row_finished: bool = True
    row_started: asyncio.Event = field(default_factory=asyncio.Event)
    visits: list[Candidate] = field(default_factory=list)
    reads: list[RecordInput] = field(default_factory=list)
    materialized: bool = False


@dataclass
class Discovery(DiscoverContainer):
    harness: Harness | None = None


class SimulatedDiscovery(DiscoverPipe):
    def __init__(self) -> None:
        self.container: Discovery = Discovery()

    def prepare_user_directory(self, *, directory: str, mode: int) -> Self:
        if self.container.input is None or self.container.harness is None:
            raise RuntimeError("discovery requires roots and fixture")
        if directory != "presets" or mode != 0o700:
            raise AssertionError("mutable directory policy changed")
        if self.container.input != DiscoverInput(
            self.container.harness.store.root, self.container.harness.assets.root
        ):
            raise AssertionError("parent discovery sent different roots")
        self.container.user_directory = self.container.input.user_root / directory
        return self

    def read_builtin_entries(self, *, directory: str, pattern: str) -> Self:
        if self.container.input is None or self.container.harness is None:
            raise RuntimeError("builtin discovery requires roots and fixture")
        if directory != "characters" or pattern != "*.json":
            raise AssertionError("builtin discovery policy changed")
        self.container.builtin_entries = tuple(
            self.container.input.assets_root / directory / f"{name}.json"
            for name in self.container.harness.builtin_names
        )
        return self

    def read_user_entries(self, *, pattern: str) -> Self:
        if self.container.user_directory is None or self.container.harness is None:
            raise RuntimeError("user discovery requires prepared mutable directory")
        if pattern != "*.json":
            raise AssertionError("user discovery policy changed")
        self.container.user_entries = tuple(
            self.container.user_directory / f"{name}.json"
            for name in self.container.harness.user_names
        )
        return self

    def order_sources(self) -> Self:
        if self.container.builtin_entries is None or self.container.user_entries is None:
            raise RuntimeError("source ordering requires both completed discoveries")
        self.container.candidates = tuple(
            Candidate(path.stem, "builtin") for path in sorted(self.container.builtin_entries)
        ) + tuple(Candidate(path.stem, "user") for path in sorted(self.container.user_entries))
        return self

    def materialize(self) -> tuple[Candidate, ...]:
        if self.container.candidates is None:
            raise RuntimeError("discovery requires ordered candidates")
        return self.container.candidates


class SimulatedEntry(EntryPipe):
    def project_summary(self) -> Self:
        if self.container.input is None or self.container.record is None:
            raise RuntimeError("summary requires source and completed record read")
        record = self.container.record.record
        if record is None:
            self.container.output = EntryOutput(None)
        else:
            # Avatars are omitted here; separate avatar rehearsals cover references.
            if record.avatar is not None:
                raise AssertionError("list fixture unexpectedly contains an avatar")
            self.container.output = EntryOutput(
                PresetSummary(
                    record.preset_name,
                    record.character.mind.name,
                    record.revision,
                    record.updated_at,
                    None,
                    self.container.input.origin,
                )
            )
        return self


def prepare(root: Path, monkeypatch: pytest.MonkeyPatch, *, empty: bool = False) -> Harness:
    user_root, assets_root = root / "mutable", root / "assets"
    user_root.mkdir(mode=0o700)
    assets_root.mkdir(mode=0o700)
    rows: dict[tuple[Origin, str], Fixture] = (
        {}
        if empty
        else {
            ("builtin", "alpha"): available(PresetName("alpha"), "Builtin Alpha", 1),
            ("builtin", "zeta"): available(PresetName("zeta"), "Builtin Zeta", 2),
            ("user", "alpha"): available(PresetName("alpha"), "User Alpha", 9),
            ("user", "beta"): available(PresetName("beta"), "User Beta", 3),
            ("user", "gone"): Absent("missing"),
        }
    )
    harness = Harness(
        FileStore(user_root),
        FileStore(assets_root),
        LockRegistry(),
        () if empty else ("zeta", "alpha"),
        () if empty else ("gone", "beta", "alpha"),
        rows,
    )
    harness.admitted_names = {
        name: PresetName(name) for name in harness.builtin_names + harness.user_names
    }

    class Entry(SimulatedEntry):
        def materialize(self) -> EntryOutput:
            if self.container.output is None:
                raise RuntimeError("entry output requires projection, including completed absence")
            harness.row_finished = True
            return self.container.output

    class Listing(ListPipe):
        def materialize(self) -> tuple[PresetSummary, ...]:
            if self.container.candidates is None:
                raise RuntimeError("list output requires completed discovery")
            if len(self.container.entries) != len(self.container.candidates):
                raise AssertionError("list materialized before all entries completed")
            harness.materialized = True
            return tuple(
                entry.summary for entry in self.container.entries if entry.summary is not None
            )

    def list_factory(value: Path) -> ListPipe:
        pipe = Listing()
        pipe.container.input = value
        return pipe

    def discover_factory(value: DiscoverInput) -> DiscoverPipe:
        pipe = SimulatedDiscovery()
        pipe.container.input = value
        pipe.container.harness = harness
        return pipe

    def entry_factory(value: Candidate) -> EntryPipe:
        if not harness.row_finished:
            raise AssertionError("next listing row started before prior row completed")
        harness.row_finished = False
        harness.visits.append(deepcopy(value))
        harness.current = Case(
            ReadInput(value.name),
            harness.admitted_names[value.name],
            harness.rows.get(("user", value.name), Absent("missing")),
            harness.rows.get(("builtin", value.name), Absent("missing")),
            harness.store,
            harness.assets,
            harness.locks,
        )
        harness.row_started.set()
        pipe = Entry()
        pipe.container.input = value
        return pipe

    def name_factory(value: str) -> NamePipe:
        if harness.current is None:
            raise RuntimeError("name child requires current source row")
        pipe = SimulatedName()
        pipe.container.input = value
        pipe.container.case = harness.current
        return pipe

    def record_factory(value: RecordInput) -> RecordPipe:
        if harness.current is None:
            raise RuntimeError("record child requires current source row")
        harness.reads.append(deepcopy(value))
        pipe = SimulatedRecord()
        pipe.container.input = value
        pipe.container.case = harness.current
        pipe.container.fixture = (
            harness.current.builtin if value.directory == "characters" else harness.current.user
        )
        return pipe

    monkeypatch.setattr(ListPipe, "get", staticmethod(list_factory))
    monkeypatch.setattr(DiscoverPipe, "get", staticmethod(discover_factory))
    monkeypatch.setattr(EntryPipe, "get", staticmethod(entry_factory))
    monkeypatch.setattr(NamePipe, "get", staticmethod(name_factory))
    monkeypatch.setattr(RecordPipe, "get", staticmethod(record_factory))
    return harness


async def test_normalized_filename_cannot_redirect_to_a_different_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = prepare(tmp_path, monkeypatch)
    harness.builtin_names = (" alpha ",)
    harness.admitted_names[" alpha "] = PresetName("alpha")
    with pytest.raises(PresetValidationError) as caught:
        await run(harness.store, assets=harness.assets, locks=harness.locks)
    assert caught.value.code == "invalid_preset_name"
    assert harness.reads == []
    assert not harness.materialized
    assert not harness.locks.named("preset", "alpha").locked()


@pytest.mark.parametrize("empty", [False, True])
async def test_source_order_homonyms_and_completed_absence_survive_real_composition(
    empty: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = prepare(tmp_path, monkeypatch, empty=empty)
    before = deepcopy(harness.rows)
    output = await run(harness.store, assets=harness.assets, locks=harness.locks)
    assert [(row.origin, row.preset_name, row.display_name, row.revision) for row in output] == (
        []
        if empty
        else [
            ("builtin", "alpha", "Builtin Alpha", 1),
            ("builtin", "zeta", "Builtin Zeta", 2),
            ("user", "alpha", "User Alpha", 9),
            ("user", "beta", "User Beta", 3),
        ]
    )
    assert [(value.directory, value.name) for value in harness.reads] == (
        []
        if empty
        else [
            ("characters", "alpha"),
            ("characters", "zeta"),
            ("presets", "alpha"),
            ("presets", "beta"),
            ("presets", "gone"),
        ]
    )
    assert harness.rows == before and harness.materialized
    assert list(harness.store.root.iterdir()) == list(harness.assets.root.iterdir()) == []
    assert all(not harness.locks.named("preset", row.name).locked() for row in harness.visits)


async def test_bad_source_aborts_instead_of_skipping_or_falling_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_preset_read_connections import Rejected

    harness = prepare(tmp_path, monkeypatch)
    harness.rows[("builtin", "zeta")] = Rejected("invalid_record")
    with pytest.raises(ValueError, match="invalid preset record"):
        await run(harness.store, assets=harness.assets, locks=harness.locks)
    assert [(value.directory, value.name) for value in harness.reads] == [
        ("characters", "alpha"),
        ("characters", "zeta"),
    ]
    assert not harness.materialized
    assert not harness.locks.named("preset", "zeta").locked()


async def test_cancel_waiting_row_does_not_read_or_start_later_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = prepare(tmp_path, monkeypatch)
    lock = harness.locks.named("preset", "alpha")
    async with lock:
        task = asyncio.create_task(run(harness.store, assets=harness.assets, locks=harness.locks))
        try:
            await asyncio.wait_for(harness.row_started.wait(), timeout=1)
            assert harness.reads == []
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert lock.locked()
    assert harness.visits == [Candidate("alpha", "builtin")]
    assert not harness.materialized
    assert not lock.locked()
