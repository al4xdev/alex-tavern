"""Filesystem tests use only synthetic tmp_path roots and injected failures."""

import json
import os
import stat
import tempfile
from pathlib import Path
from types import TracebackType
from typing import NoReturn, cast
from unittest.mock import MagicMock

import pytest

from backend_logic.storage import (
    AtomicWriteError,
    FileStore,
    JsonValue,
    PublicationStatus,
    UnsafePathError,
    validate_identity,
)


@pytest.mark.parametrize("payload", [b"", b"\x00\xff\x01", "Memória 猫 🐈".encode()])
def test_bytes_round_trip_private_permissions_and_receipt(tmp_path: Path, payload: bytes) -> None:
    store = FileStore(tmp_path)
    receipt = store.write_bytes("nested/deeper/record.bin", payload)
    assert store.read_bytes("nested/deeper/record.bin") == payload
    assert receipt.path == tmp_path / "nested/deeper/record.bin"
    assert receipt.size_bytes == len(payload)
    assert receipt.published and receipt.durable
    assert receipt.status is PublicationStatus.DURABLE
    assert stat.S_IMODE(receipt.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(receipt.path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(receipt.path.parent.parent.stat().st_mode) == 0o700
    assert list(receipt.path.parent.iterdir()) == [receipt.path]


def test_json_round_trip_and_missing_are_distinct(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    value: JsonValue = {"pensamento": "memória 猫", "items": [True, False, None, 2, 1.25]}
    store.write_json("record.json", value)
    assert store.read_json("record.json") == value
    assert "猫" in (tmp_path / "record.json").read_text()
    store.write_json("null.json", None)
    assert store.read_json("null.json") is None
    with pytest.raises(FileNotFoundError):
        store.read_json("absent.json")
    with pytest.raises(FileNotFoundError):
        store.read_bytes("missing.bin")


@pytest.mark.parametrize("value", [float("nan"), float("inf"), {1: "bad"}, (1, 2), object()])
def test_invalid_json_is_not_published(tmp_path: Path, value: object) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("record.json", b"previous")
    with pytest.raises(AtomicWriteError) as caught:
        store.write_json("record.json", cast(JsonValue, value))
    assert caught.value.phase == "serialize"
    assert caught.value.receipt.status is PublicationStatus.NOT_PUBLISHED
    assert caught.value.receipt.size_bytes is None
    assert store.read_bytes("record.json") == b"previous"
    assert len(list(tmp_path.iterdir())) == 1


@pytest.mark.parametrize("payload", [b"NaN", b"Infinity", b"1e999", b"{", b"\xff"])
def test_corrupt_json_never_becomes_a_default(tmp_path: Path, payload: bytes) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("record.json", payload)
    with pytest.raises((ValueError, UnicodeError)):
        store.read_json("record.json")


@pytest.mark.parametrize(
    "relative",
    [
        "",
        ".",
        "..",
        "/absolute",
        "../outside",
        "a/../b",
        "a/./b",
        "a//b",
        "a/",
        "a\\b",
        "a\0b",
        "C:foo",
    ],
)
def test_invalid_relative_paths_never_touch_outside(tmp_path: Path, relative: str) -> None:
    root = tmp_path / "root"
    root.mkdir()
    sentinel = tmp_path / "outside"
    sentinel.write_bytes(b"untouched")
    store = FileStore(root)
    for operation in (store.path, store.read_bytes, store.read_json):
        with pytest.raises(UnsafePathError):
            operation(relative)
    with pytest.raises(UnsafePathError):
        store.write_bytes(relative, b"overwrite")
    assert not list(root.iterdir())
    assert sentinel.read_bytes() == b"untouched"


@pytest.mark.parametrize("identity", ["", ".", "..", "a/b", "a\\b", " x", "猫", "a" * 129])
def test_invalid_identity(identity: str) -> None:
    with pytest.raises(UnsafePathError):
        validate_identity(identity)


def test_identity_is_not_normalized() -> None:
    assert validate_identity("Session_12.v1-test") == "Session_12.v1-test"


@pytest.mark.parametrize("kind", ["file", "directory", "dangling", "internal"])
def test_symlinks_are_rejected_without_touching_target(tmp_path: Path, kind: str) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "record"
    sentinel.write_bytes(b"original")
    link = root / "link"
    if kind == "file":
        link.symlink_to(sentinel)
        relative = "link"
    elif kind == "dangling":
        link.symlink_to(outside / "absent")
        relative = "link"
    elif kind == "internal":
        (root / "real").mkdir()
        link.symlink_to(root / "real", target_is_directory=True)
        relative = "link/record"
    else:
        link.symlink_to(outside, target_is_directory=True)
        relative = "link/record"
    store = FileStore(root)
    with pytest.raises(UnsafePathError):
        store.read_bytes(relative)
    with pytest.raises(UnsafePathError):
        store.write_bytes(relative, b"new")
    assert sentinel.read_bytes() == b"original"
    assert link.is_symlink()
    assert not (outside / "absent").exists()


def test_root_and_ancestor_symlinks_are_rejected(tmp_path: Path) -> None:
    actual = tmp_path / "actual"
    actual.mkdir()
    (actual / "child").mkdir()
    link = tmp_path / "link"
    link.symlink_to(actual, target_is_directory=True)
    with pytest.raises(UnsafePathError):
        FileStore(link)
    with pytest.raises(UnsafePathError):
        FileStore(link / "child")


def test_root_is_rechecked_after_construction(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    store = FileStore(root)
    root.rename(tmp_path / "previous")
    target = tmp_path / "target"
    target.mkdir()
    root.symlink_to(target, target_is_directory=True)
    with pytest.raises(UnsafePathError):
        store.write_bytes("record", b"unsafe")
    assert not list(target.iterdir())


def test_existing_file_permissions_are_replaced_not_inherited(tmp_path: Path) -> None:
    target = tmp_path / "record"
    target.write_bytes(b"old")
    target.chmod(0o666)
    FileStore(tmp_path).write_bytes("record", b"new")
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "stage",
    [
        "temporary",
        "fdopen",
        "write",
        "flush",
        "file_fsync",
        "file_close",
        "replace",
        "directory_fsync",
        "close",
    ],
)
def test_failure_receipt_cleanup_and_publication_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    store = FileStore(tmp_path)
    target = tmp_path / "record"
    target.write_bytes(b"old")
    unrelated = tmp_path / ".atomic-not-owned.tmp"
    unrelated.write_bytes(b"keep")
    original_fdopen = os.fdopen
    original_fsync = os.fsync
    original_close = os.close

    def fail(*args: object, **kwargs: object) -> NoReturn:
        raise OSError("injected failure")

    def fdopen(fd: int, mode: str) -> object:
        if stage == "fdopen":
            raise OSError("fdopen failure")
        stream = original_fdopen(fd, mode)
        wrapped = MagicMock(wraps=stream)
        wrapped.__enter__.return_value = wrapped
        wrapped.__exit__.side_effect = stream.__exit__
        if stage == "file_close":

            def fail_file_close(
                exc_type: type[BaseException] | None,
                exc: BaseException | None,
                tb: TracebackType | None,
            ) -> None:
                stream.__exit__(exc_type, exc, tb)
                raise OSError("file close failure")

            wrapped.__exit__.side_effect = fail_file_close
        if stage in {"write", "flush"}:
            getattr(wrapped, stage).side_effect = fail
        return wrapped

    def fsync(fd: int) -> None:
        directory = stat.S_ISDIR(os.fstat(fd).st_mode)
        if (stage == "file_fsync" and not directory) or (stage == "directory_fsync" and directory):
            raise OSError("fsync failure")
        original_fsync(fd)

    def close(fd: int) -> None:
        directory = stat.S_ISDIR(os.fstat(fd).st_mode)
        original_close(fd)
        if stage == "close" and directory:
            raise OSError("close failure after actual close")

    monkeypatch.setattr(os, "fdopen", fdopen)
    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "close", close)
    if stage == "temporary":
        monkeypatch.setattr(tempfile, "mkstemp", fail)
    if stage == "replace":
        monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(AtomicWriteError) as caught:
        store.write_bytes("record", b"new")
    error = caught.value
    published = stage in {"directory_fsync", "close"}
    assert error.receipt.published is published
    assert error.receipt.durable is (stage == "close")
    assert error.phase == ("temporary" if stage == "fdopen" else stage)
    assert not error.cleanup_failed
    assert target.read_bytes() == (b"new" if published else b"old")
    assert set(tmp_path.iterdir()) == {target, unrelated}
    assert unrelated.read_bytes() == b"keep"


def test_cleanup_error_preserves_original_failure_and_reports_owned_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("record", b"old")

    def fail_replace(*args: object) -> None:
        raise OSError("replace failed")

    def fail_unlink(*args: object, **kwargs: object) -> None:
        raise OSError("cleanup failed")

    monkeypatch.setattr(os, "replace", fail_replace)
    monkeypatch.setattr(Path, "unlink", fail_unlink)
    with pytest.raises(AtomicWriteError) as caught:
        store.write_bytes("record", b"new")
    error = caught.value
    assert error.phase == "replace"
    assert error.cleanup_failed and not error.receipt.published
    assert error.temporary_path is not None
    assert error.temporary_path.parent == tmp_path
    assert error.temporary_path.read_bytes() == b"new"
    assert isinstance(error.__cause__, OSError)
    assert str(error.__cause__) == "replace failed"
    assert (tmp_path / "record").read_bytes() == b"old"


def test_publication_order_has_no_partial_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    target = tmp_path / "record"
    target.write_bytes(b"old")
    events: list[str] = []
    original_fsync, original_replace = os.fsync, os.replace

    def fsync(fd: int) -> None:
        directory = stat.S_ISDIR(os.fstat(fd).st_mode)
        events.append("directory_fsync" if directory else "file_fsync")
        assert target.read_bytes() == (b"new" if directory else b"old")
        original_fsync(fd)

    def replace(source: Path, destination: Path) -> None:
        events.append("replace")
        assert source.parent == destination.parent == tmp_path
        assert source.read_bytes() == b"new"
        assert destination.read_bytes() == b"old"
        original_replace(source, destination)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    store.write_bytes("record", b"new")
    assert events == ["file_fsync", "replace", "directory_fsync"]


def test_parent_creation_failure_is_prepublication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)

    def fail(fd: int) -> None:
        raise OSError("new directory durability failure")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(AtomicWriteError) as caught:
        store.write_bytes("parent/record", b"new")
    assert caught.value.phase == "prepare"
    assert not caught.value.receipt.published
    assert (tmp_path / "parent").is_dir()  # NOT_PUBLISHED is not "no effects".
    assert not (tmp_path / "parent/record").exists()


def test_existing_nondirectory_parent_and_missing_root_are_errors(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("record", b"old")
    # Path preflight precedes publication and propagates filesystem path errors.
    with pytest.raises(NotADirectoryError):
        store.write_bytes("record/child", b"new")
    assert store.read_bytes("record") == b"old"
    with pytest.raises(NotADirectoryError):
        FileStore(tmp_path / "missing")
    with pytest.raises(NotADirectoryError):
        FileStore(tmp_path / "record")


def test_nonregular_read_is_rejected_without_blocking(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "fifo", mode=0o600)
    with pytest.raises(ValueError, match="regular file"):
        FileStore(tmp_path).read_bytes("fifo")


@pytest.mark.parametrize(
    "payload",
    [b'{"key": 1, "key": 2}', b'{"nested": {"key": 1, "key": 2}}', b'{"a": 1, "\\u0061": 2}'],
)
def test_duplicate_json_keys_are_rejected(tmp_path: Path, payload: bytes) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("record", payload)
    with pytest.raises(ValueError, match="duplicate keys"):
        store.read_json("record")


def test_json_root_types_are_preserved(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    values: list[JsonValue] = [True, 1, "text", [1], {"item": False}]
    for value in values:
        store.write_json("record", value)
        assert type(store.read_json("record")) is type(value)
        assert json.loads(store.read_bytes("record")) == value
