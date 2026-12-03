"""Stable runtime lock identity and cancellation without pruning or busy waits."""

import asyncio
from pathlib import Path

import pytest

from backend_logic.storage import FileStore, LockRegistry, UnsafePathError


async def test_registry_identity_namespaces_and_unicode_names() -> None:
    registry = LockRegistry()
    assert registry.session("one") is registry.session("one")
    assert registry.session("one") is not registry.session("two")
    assert registry.named("scenario", "Café da manhã") is registry.named(
        "scenario", "Café da manhã"
    )
    assert registry.named("scenario", "one") is not registry.named("preset", "one")
    assert registry.session("one") is not registry.named("session", "one")
    assert registry.named("a", "b:c") is not registry.named("a.b", "c")
    assert registry.named("scenario", " Café ") is not registry.named("scenario", "Café")
    assert LockRegistry().session("one") is not registry.session("one")


@pytest.mark.parametrize("value", ["", " ", "\t", "name\0", "line\n", "name\x7f"])
async def test_invalid_named_resource(value: str) -> None:
    with pytest.raises(ValueError):
        LockRegistry().named("scenario", value)


async def test_invalid_lock_identities_and_types() -> None:
    registry = LockRegistry()
    with pytest.raises(UnsafePathError):
        registry.session("../escape")
    with pytest.raises(UnsafePathError):
        registry.named("bad/namespace", "record")
    with pytest.raises(ValueError):
        registry.named("scenario", None)  # type: ignore[arg-type]


async def test_waiter_cancellation_does_not_create_parallel_lock(tmp_path: Path) -> None:
    registry = LockRegistry()
    lock = registry.session("record")
    waiting = asyncio.Event()
    acquired = asyncio.Event()
    await lock.acquire()

    async def wait() -> None:
        waiting.set()
        async with registry.session("record"):
            acquired.set()

    cancelled = asyncio.create_task(wait())
    await waiting.wait()  # wait() runs until its acquire suspends.
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    assert lock.locked()
    assert registry.session("record") is lock
    assert not acquired.is_set()

    waiting.clear()
    survivor = asyncio.create_task(wait())
    await waiting.wait()
    # Filesystem deletion does not retire the registry identity or its waiters.
    store = FileStore(tmp_path)
    store.write_bytes("record", b"old")
    store.path("record").unlink()
    assert registry.session("record") is lock
    assert not acquired.is_set()
    lock.release()
    await survivor
    assert acquired.is_set()
    assert not lock.locked()
    assert registry.session("record") is lock


async def test_cancelled_owner_releases_to_waiter_without_replaying_write(tmp_path: Path) -> None:
    registry = LockRegistry()
    store = FileStore(tmp_path)
    entered = asyncio.Event()
    waiter_started = asyncio.Event()
    never = asyncio.Event()
    seen: list[bytes] = []

    async def owner() -> None:
        async with registry.session("record"):
            store.write_bytes("record", b"published")
            entered.set()
            await never.wait()

    async def reader() -> None:
        waiter_started.set()
        async with registry.session("record"):
            seen.append(store.read_bytes("record"))

    owning = asyncio.create_task(owner())
    await entered.wait()
    reading = asyncio.create_task(reader())
    await waiter_started.wait()
    assert not seen
    owning.cancel()
    with pytest.raises(asyncio.CancelledError):
        await owning
    await reading
    assert seen == [b"published"]
    assert not registry.session("record").locked()


async def test_serialized_read_modify_write_retains_all_updates(tmp_path: Path) -> None:
    registry = LockRegistry()
    store = FileStore(tmp_path)
    store.write_json("counter", 0)
    first_inside = asyncio.Event()
    release_first = asyncio.Event()
    second_waiting = asyncio.Event()
    order: list[str] = []

    async def first() -> None:
        async with registry.session("counter"):
            value = store.read_json("counter")
            assert type(value) is int
            first_inside.set()
            await release_first.wait()
            store.write_json("counter", value + 1)
            order.append("first")

    async def second() -> None:
        second_waiting.set()
        async with registry.session("counter"):
            value = store.read_json("counter")
            assert type(value) is int
            store.write_json("counter", value + 1)
            order.append("second")

    task1 = asyncio.create_task(first())
    await first_inside.wait()
    task2 = asyncio.create_task(second())
    await second_waiting.wait()
    assert store.read_json("counter") == 0  # Test observation, not a domain read API.
    release_first.set()
    await asyncio.gather(task1, task2)
    assert order == ["first", "second"]
    assert store.read_json("counter") == 2


async def test_independent_resources_can_progress_while_one_is_locked() -> None:
    registry = LockRegistry()
    async with (
        registry.session("busy"),
        registry.session("independent"),
        registry.named("scenario", "other"),
    ):
        assert registry.session("busy").locked()


async def test_named_lock_waiters_and_exception_release() -> None:
    registry = LockRegistry()
    lock = registry.named("scenario", "Café")
    with pytest.raises(ValueError, match="operation failed"):
        async with lock:
            raise ValueError("operation failed")
    assert not lock.locked()
    async with registry.named("scenario", "Café"):
        assert lock.locked()


def test_registry_rejects_second_event_loop() -> None:
    registry = LockRegistry()

    async def obtain() -> None:
        registry.session("record")

    asyncio.run(obtain())
    with pytest.raises(RuntimeError, match="one event loop"):
        asyncio.run(obtain())


def test_registry_construction_does_not_require_or_create_event_loop() -> None:
    registry = LockRegistry()
    with pytest.raises(RuntimeError, match="no running event loop"):
        registry.session("record")


async def test_cancellation_after_wakeup_passes_lock_to_next_waiter() -> None:
    registry = LockRegistry()
    lock = registry.named("scenario", "Café")
    first_waiting, second_waiting = asyncio.Event(), asyncio.Event()
    acquired: list[str] = []
    await lock.acquire()

    async def waiter(name: str, waiting: asyncio.Event) -> None:
        waiting.set()
        async with registry.named("scenario", "Café"):
            acquired.append(name)

    first = asyncio.create_task(waiter("first", first_waiting))
    await first_waiting.wait()
    second = asyncio.create_task(waiter("second", second_waiting))
    await second_waiting.wait()
    lock.release()
    first.cancel()  # Its future is ready but it has not resumed to own the lock.
    with pytest.raises(asyncio.CancelledError):
        await first
    await second
    assert acquired == ["second"]
    assert registry.named("scenario", "Café") is lock
    assert not lock.locked()
