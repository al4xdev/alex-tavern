"""The redacted plugin journal and per-plugin spaces (config, storage, events).

Spaces are built on an explicit host: the process-wide slot belongs to boot, which the boot
tests exercise in subprocesses.
"""

import json
import threading
from pathlib import Path

import pytest

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.journal.append.run import run as append
from backend_logic.plugins.journal.contracts import AppendInput, ReadInput
from backend_logic.plugins.journal.read.run import run as read
from backend_logic.plugins.journal.sink import JournalSink
from backend_logic.plugins.space.contracts import SpaceSetup
from backend_logic.plugins.space.handle import PluginSpace
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.storage.files import JsonValue

ALPHA = PluginId("fixture.alpha")
BETA = PluginId("fixture.beta")


def test_details_are_redacted_before_they_are_written(tmp_path: Path) -> None:
    details: dict[str, JsonValue] = {
        "api_key": "sk-1",
        "apiKey": "sk-2",
        "headers": {"Authorization": "Bearer x", "X-Api-Key": "k", "Accept": "json"},
        "nested": [{"refresh_token": "t", "keep": "value"}],
        "Cookie": "session=1",
        "password": {"anything": "inside"},
        "url": "https://api.example/v1/chat?key=secret#frag",
        "endpoint": "http://localhost:8080/x?token=abc",
        "monkey": "banana",
        "tokens": 12,
        "note": "plain text with ? stays",
    }
    written = append(
        AppendInput(plugin_id=ALPHA, event="model.call", details=details), data_root=tmp_path
    )
    raw = (tmp_path / "plugins" / "events.jsonl").read_text(encoding="utf-8")
    for secret in ("sk-1", "sk-2", "Bearer", "session=1", "inside", "key=secret", "abc", "frag"):
        assert secret not in raw
    record = json.loads(raw)
    assert set(record) == {"ts", "event", "plugin_id", "details"}
    assert record["details"] == {
        "api_key": "<redacted>",
        "apiKey": "<redacted>",
        "headers": {"Authorization": "<redacted>", "X-Api-Key": "<redacted>", "Accept": "json"},
        "nested": [{"refresh_token": "<redacted>", "keep": "value"}],
        "Cookie": "<redacted>",
        "password": "<redacted>",
        "url": "https://api.example/v1/chat",
        "endpoint": "http://localhost:8080/x",
        "monkey": "banana",
        "tokens": 12,
        "note": "plain text with ? stays",
    }
    assert written.details == record["details"]
    assert (tmp_path / "plugins" / "events.jsonl").stat().st_mode & 0o777 == 0o600


def test_read_returns_the_newest_complete_events_oldest_first(tmp_path: Path) -> None:
    sink = JournalSink(tmp_path)
    for index in range(5):
        sink.event(ALPHA if index % 2 == 0 else BETA, "tick", {"index": index})
    path = tmp_path / "plugins" / "events.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write("not json\n")
        handle.write('{"ts": "x", "event": "torn", "plugin_id": "fixture.alpha"')

    every = read(ReadInput(plugin_id=None, limit=3), data_root=tmp_path).events
    assert [event.details["index"] for event in every] == [2, 3, 4]
    only_alpha = read(ReadInput(plugin_id=ALPHA, limit=10), data_root=tmp_path).events
    assert [event.details["index"] for event in only_alpha] == [0, 2, 4]
    assert read(ReadInput(plugin_id=None, limit=0), data_root=tmp_path).events == ()
    empty_root = tmp_path / "empty"
    empty_root.mkdir()
    assert read(ReadInput(plugin_id=None, limit=5), data_root=empty_root).events == ()


def test_concurrent_appends_keep_whole_lines(tmp_path: Path) -> None:
    sink = JournalSink(tmp_path)

    def burst(worker: int) -> None:
        for index in range(25):
            sink.event(ALPHA, "burst", {"worker": worker, "index": index, "pad": "x" * 512})

    threads = [threading.Thread(target=burst, args=(worker,)) for worker in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    events = read(ReadInput(plugin_id=ALPHA, limit=1000), data_root=tmp_path).events
    assert len(events) == 100


def test_unserializable_details_fail_before_writing(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        append(
            AppendInput(plugin_id=ALPHA, event="bad", details={"value": float("nan")}),
            data_root=tmp_path,
        )
    assert not (tmp_path / "plugins" / "events.jsonl").exists()


def test_plugin_space_config_storage_and_events(tmp_path: Path) -> None:
    host = SpaceHost(SpaceSetup(data_root=tmp_path))
    space = PluginSpace(host, ALPHA)
    assert space.read_config() == {}

    space.write_config({"enabled": True})
    updated = space.update_config(lambda current: {**current, "count": 1})
    assert updated == {"enabled": True, "count": 1}
    assert PluginSpace(host, ALPHA).read_config() == updated
    assert PluginSpace(host, BETA).read_config() == {}
    config_file = tmp_path / "plugins" / "config" / "fixture.alpha.json"
    assert json.loads(config_file.read_text(encoding="utf-8")) == updated

    storage = space.storage()
    storage.write_json("cache/session.json", {"value": "x"})
    assert (tmp_path / "plugins/storage/fixture.alpha/cache/session.json").is_file()
    assert space.storage_root().stat().st_mode & 0o777 == 0o700
    with pytest.raises(ValueError):
        storage.write_json("../escape.json", {})

    space.event("translated", {"chars": 12, "token": "t"})
    events = read(ReadInput(plugin_id=ALPHA, limit=10), data_root=tmp_path).events
    assert [(event.event, dict(event.details)) for event in events] == [
        ("permission_access", {"permission": "config.write"}),
        ("permission_access", {"permission": "config.write"}),
        ("translated", {"chars": 12, "token": "<redacted>"}),
    ]


def test_space_lock_is_per_plugin_and_reentrant(tmp_path: Path) -> None:
    host = SpaceHost(SpaceSetup(data_root=tmp_path))
    alpha_space, beta_space = PluginSpace(host, ALPHA), PluginSpace(host, BETA)
    entered = threading.Event()
    with alpha_space.lock(), alpha_space.lock():
        other = threading.Thread(target=lambda: _hold(beta_space, entered))
        other.start()
        other.join(timeout=5)
    assert entered.is_set()

    with pytest.raises(ValueError, match="must be a JSON object"):
        config = tmp_path / "plugins" / "config" / "fixture.beta.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text("[1]", encoding="utf-8")
        beta_space.read_config()


def _hold(space: PluginSpace, entered: threading.Event) -> None:
    with space.lock():
        entered.set()
