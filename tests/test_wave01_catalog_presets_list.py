"""Production list aggregation; discovery and row reading are external child seams."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest

from backend_logic.catalog.presets.contracts import AvatarReference, PresetName, PresetSummary
from backend_logic.catalog.presets.list.contracts import Candidate
from backend_logic.catalog.presets.list.discover import run as discovering
from backend_logic.catalog.presets.list.discover.contracts import Input as DiscoverInput
from backend_logic.catalog.presets.list.entry import run as reading_entry
from backend_logic.catalog.presets.list.entry.contracts import Output as EntryOutput
from backend_logic.catalog.presets.list.pipeline import Pipe
from backend_logic.catalog.presets.list.run import run
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


def summary(candidate: Candidate, revision: int) -> PresetSummary:
    name = PresetName(candidate.name)
    return PresetSummary(
        name,
        f"{candidate.origin} {candidate.name}",
        revision,
        datetime(2026, 10, revision, tzinfo=UTC),
        AvatarReference(name, revision, "image/webp", "a" * 64, 32),
        candidate.origin,
    )


def test_materialize_requires_discovery_even_without_rows(tmp_path: Path) -> None:
    pipe = Pipe.get(tmp_path)
    with pytest.raises(RuntimeError, match="completed discovery"):
        pipe.materialize()


def test_materialize_requires_exact_completed_entry_count(tmp_path: Path) -> None:
    pipe = Pipe.get(tmp_path)
    pipe.container.candidates = (Candidate("alpha", "builtin"),)
    with pytest.raises(RuntimeError, match="all candidate entries completed"):
        pipe.materialize()
    pipe.container.entries.extend((EntryOutput(None), EntryOutput(None)))
    with pytest.raises(RuntimeError, match="all candidate entries completed"):
        pipe.materialize()


def test_materialize_empty_catalog_and_completed_absence(tmp_path: Path) -> None:
    pipe = Pipe.get(tmp_path)
    pipe.container.candidates = ()
    assert pipe.materialize() == ()
    pipe.container.candidates = (Candidate("gone", "user"),)
    pipe.container.entries.append(EntryOutput(None))
    assert pipe.materialize() == ()
    assert pipe.container.entries == [EntryOutput(None)]


def test_materialize_preserves_source_order_homonyms_and_metadata(tmp_path: Path) -> None:
    # Valid mid-pipeline fixture: discovery and all child calls have completed.
    candidates = (
        Candidate("zeta", "builtin"),
        Candidate("alpha", "user"),
        Candidate("gone", "user"),
        Candidate("zeta", "user"),
    )
    first, second, last = (
        summary(candidates[0], 1),
        summary(candidates[1], 2),
        summary(candidates[3], 3),
    )
    entries = [EntryOutput(first), EntryOutput(second), EntryOutput(None), EntryOutput(last)]
    pipe = Pipe.get(tmp_path)
    pipe.container.candidates = candidates
    pipe.container.entries.extend(entries)
    assert pipe.materialize() == (first, second, last)
    assert pipe.materialize() == (first, second, last)
    assert pipe.container.input == tmp_path
    assert pipe.container.candidates == candidates
    assert pipe.container.entries == entries


async def test_real_run_passes_resources_and_preserves_child_sequence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assets_root = tmp_path / "assets"
    assets_root.mkdir()
    store, assets, locks = FileStore(tmp_path), FileStore(assets_root), LockRegistry()
    candidates = (
        Candidate("zeta", "builtin"),
        Candidate("alpha", "user"),
        Candidate("gone", "user"),
        Candidate("zeta", "user"),
    )
    rows = (
        EntryOutput(summary(candidates[0], 1)),
        EntryOutput(summary(candidates[1], 2)),
        EntryOutput(None),
        EntryOutput(summary(candidates[3], 3)),
    )
    visits: list[Candidate] = []
    discoveries: list[DiscoverInput] = []

    def discover(initial: DiscoverInput) -> tuple[Candidate, ...]:
        discoveries.append(initial)
        return candidates

    async def read_entry(
        candidate: Candidate, *, store: FileStore, assets: FileStore, locks: LockRegistry
    ) -> EntryOutput:
        assert store is expected_store and assets is expected_assets and locks is expected_locks
        index = len(visits)
        assert candidate == candidates[index]
        visits.append(candidate)
        return rows[index]

    expected_store, expected_assets, expected_locks = store, assets, locks
    monkeypatch.setattr(discovering, "run", discover)
    monkeypatch.setattr(reading_entry, "run", read_entry)
    output = await run(store, assets=assets, locks=locks)
    assert discoveries == [DiscoverInput(tmp_path, assets_root)]
    assert visits == list(candidates)
    assert output == (rows[0].summary, rows[1].summary, rows[3].summary)


async def test_failed_or_cancelled_child_aborts_without_skipping_or_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    locks = LockRegistry()
    candidates = (Candidate("broken", "builtin"), Candidate("later", "user"))
    visits: list[Candidate] = []
    failure: BaseException = ValueError("corrupt preset")

    def discover(initial: DiscoverInput) -> tuple[Candidate, ...]:
        assert initial == DiscoverInput(tmp_path, tmp_path)
        return candidates

    async def read_entry(
        candidate: Candidate, *, store: FileStore, assets: FileStore, locks: LockRegistry
    ) -> EntryOutput:
        visits.append(candidate)
        raise failure

    monkeypatch.setattr(discovering, "run", discover)
    monkeypatch.setattr(reading_entry, "run", read_entry)
    for failure in (ValueError("corrupt preset"), OSError("unreadable"), asyncio.CancelledError()):
        visits.clear()
        with pytest.raises(type(failure)) as caught:
            await run(store, assets=store, locks=locks)
        assert caught.value is failure
        assert visits == [candidates[0]]


async def test_failed_child_does_not_append_a_completed_absence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    pipe = Pipe.get(tmp_path)
    candidate = Candidate("broken", "user")
    pipe.container.candidates = (candidate,)

    async def read_entry(
        candidate: Candidate, *, store: FileStore, assets: FileStore, locks: LockRegistry
    ) -> EntryOutput:
        raise ValueError("corrupt preset")

    monkeypatch.setattr(reading_entry, "run", read_entry)
    with pytest.raises(ValueError, match="corrupt preset"):
        await pipe.read_entry(candidate, store=store, assets=store, locks=LockRegistry())
    assert pipe.container.entries == []
    with pytest.raises(RuntimeError, match="all candidate entries completed"):
        pipe.materialize()
