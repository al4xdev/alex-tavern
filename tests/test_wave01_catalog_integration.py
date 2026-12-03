"""Coordinator integration: actual decode/save/read/list/delete, no pipeline doubles."""

import asyncio
from pathlib import Path

import pytest

from backend_logic.catalog.scenarios.decode.contracts import Input as DecodeInput
from backend_logic.catalog.scenarios.decode.run import run as decode
from backend_logic.catalog.scenarios.delete.contracts import Input as DeleteInput
from backend_logic.catalog.scenarios.delete.run import run as delete
from backend_logic.catalog.scenarios.list.contracts import Input as ListInput
from backend_logic.catalog.scenarios.list.run import run as list_scenarios
from backend_logic.catalog.scenarios.read.contracts import Input as ReadInput
from backend_logic.catalog.scenarios.read.contracts import Output as ReadOutput
from backend_logic.catalog.scenarios.read.run import run as read
from backend_logic.catalog.scenarios.save.contracts import Input as SaveInput
from backend_logic.catalog.scenarios.save.run import run as save
from backend_logic.storage.files import FileStore, JsonValue, PublicationStatus
from backend_logic.storage.locks import LockRegistry


def authored_document() -> JsonValue:
    return {
        "controlled_character_id": "ada",
        "characters": {
            "ada": {
                "mind": {
                    "name": "Ada",
                    "personality": "cautelosa",
                    "knowledge": ["segredo de Ada"],
                },
                "body": {"name": "Ada", "outfit": "casaco azul"},
            },
            "bela": {"mind": {"name": "Bela"}, "body": {"name": "Bela"}},
        },
        "scene": {
            "location": "Estação",
            "time_of_day": "noite",
            "present_characters": ["ada", "bela"],
            "physical_facts": {"weather": "chuva"},
            "zones": {"platform": ["ada", "bela"]},
            "positions": {"ada": "platform", "bela": "platform"},
        },
        "narrator_directives": "Respeite o que cada personagem pode perceber.",
        "physical_entities": [
            {
                "entity_id": "door-id",
                "key": "station-door",
                "kind": "passage",
                "scene_key": "door",
                "dimensions": {"aperture": "closed"},
            }
        ],
    }


@pytest.mark.asyncio
async def test_actual_catalog_roundtrip_replacement_and_delete(tmp_path: Path) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    definition = decode(DecodeInput(authored_document())).definition
    receipt = await save(SaveInput("station", definition), store=store, locks=locks)
    assert receipt.publication is PublicationStatus.DURABLE
    assert list_scenarios(ListInput(tmp_path)).names == ("station",)
    loaded = await read(ReadInput("station"), store=store, locks=locks)
    assert loaded.definition == definition and loaded.definition is not definition
    assert loaded.definition.characters is not None
    loaded.definition.characters["ada"].mind.knowledge.append("not persisted")
    fresh = await read(ReadInput("station"), store=store, locks=locks)
    assert fresh.definition == definition
    assert definition.scene is not None
    definition.scene.location = "Estação vazia"
    assert (
        await save(SaveInput("station", definition), store=store, locks=locks)
    ).publication is PublicationStatus.DURABLE
    assert (await read(ReadInput("station"), store=store, locks=locks)).definition == definition
    assert (await delete(DeleteInput("station"), store=store, locks=locks)).removed is True
    assert (await delete(DeleteInput("station"), store=store, locks=locks)).removed is False
    assert list_scenarios(ListInput(tmp_path)).names == ()
    with pytest.raises(FileNotFoundError):
        await read(ReadInput("station"), store=store, locks=locks)


@pytest.mark.asyncio
async def test_duplicate_preset_rejected_before_any_publication(tmp_path: Path) -> None:
    definition = decode(DecodeInput(authored_document())).definition
    definition.character_preset_ids = {"ada": "same-preset", "bela": "same-preset"}
    with pytest.raises(ValueError, match="same character preset"):
        await save(
            SaveInput("station", definition), store=FileStore(tmp_path), locks=LockRegistry()
        )
    assert not (tmp_path / "scenarios").exists()


class TrackingStore(FileStore):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.reads: list[str] = []

    def read_json(self, relative: str) -> JsonValue:
        self.reads.append(relative)
        return super().read_json(relative)


@pytest.mark.asyncio
async def test_read_cancellation_waits_for_same_named_lock_without_reading(tmp_path: Path) -> None:
    store, locks = TrackingStore(tmp_path), LockRegistry()
    definition = decode(DecodeInput(authored_document())).definition
    await save(SaveInput("station", definition), store=store, locks=locks)
    started = asyncio.Event()

    async def attempt_read() -> ReadOutput:
        started.set()
        return await read(ReadInput("station"), store=store, locks=locks)

    async with locks.named("scenario", "station"):
        task = asyncio.create_task(attempt_read())
        try:
            async with asyncio.timeout(2):
                await started.wait()
            assert not task.done() and not store.reads
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            if not task.done():
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
    assert (await read(ReadInput("station"), store=store, locks=locks)).definition == definition
    assert store.reads == ["scenarios/station.json"]
