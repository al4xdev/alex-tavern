"""Persisted LLM evidence journal: real prepare -> sink -> file -> readers -> delete."""

import asyncio
import json
import os
import stat
from dataclasses import replace
from pathlib import Path

import pytest
from test_llm_evidence_connections import initial as evidence_input
from test_llm_evidence_connections import recovered

from backend_logic.llm.evidence.contracts import SanitizedRecord
from backend_logic.llm.evidence.journal.contracts import (
    JournalCorruptError,
    journal_lock,
    journal_path,
)
from backend_logic.llm.evidence.journal.decode.contracts import Input as DecodeInput
from backend_logic.llm.evidence.journal.decode.contracts import RecordedRequestError
from backend_logic.llm.evidence.journal.decode.run import run as decode_request
from backend_logic.llm.evidence.journal.read.page.contracts import Input as PageInput
from backend_logic.llm.evidence.journal.read.page.run import run as read_page
from backend_logic.llm.evidence.journal.read.tail.contracts import Input as TailInput
from backend_logic.llm.evidence.journal.read.tail.run import run as read_tail
from backend_logic.llm.evidence.journal.sink import JournalFactory
from backend_logic.llm.evidence.prepare import run as preparing
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName, Text
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.sessions.delete.contracts import Input as DeleteInput
from backend_logic.sessions.delete.run import run as delete_session
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry

SID = SessionId("session")


def _record(*, agent: str = "director", turn: int = 3) -> SanitizedRecord:
    source = evidence_input()
    source = replace(source, observation=replace(source.observation, agent=agent, turn_number=turn))
    return preparing.run(recovered(source, content="visible grant-1 reply"))


def _store(tmp_path: Path) -> FileStore:
    root = tmp_path / "data"
    root.mkdir(parents=True)
    return FileStore(root)


def _lines(store: FileStore) -> list[bytes]:
    return store.path(journal_path(SID)).read_bytes().splitlines(keepends=True)


async def test_sink_appends_sanitized_version1_lines_with_envelope(tmp_path: Path) -> None:
    store, locks = _store(tmp_path), LockRegistry()
    sink = JournalFactory(recorded_at=lambda: "2026-12-01T00:00:00+00:00").bind(
        store=store, locks=locks
    )
    await sink.append(SID, _record(agent="director", turn=3))
    await sink.append(SID, _record(agent="character", turn=4))

    raw = store.path(journal_path(SID)).read_bytes()
    # Known secret never persists, in any field (messages, body, response body/content).
    assert b"grant-1" not in raw
    assert stat.S_IMODE(os.stat(store.path(journal_path(SID))).st_mode) == 0o600
    lines = _lines(store)
    assert len(lines) == 2 and all(line.endswith(b"\n") for line in lines)
    first = json.loads(lines[0])
    assert first["evidence_version"] == 2 and first["kind"] == "llm_attempt"
    assert (first["ts"], first["session_id"], first["turn_number"], first["agent"]) == (
        "2026-12-01T00:00:00+00:00",
        "session",
        3,
        "director",
    )
    assert first["phase"] == "post_dispatch" and first["classification"] == "owner_private"
    assert first["request"]["messages"][1] == {"role": "user", "content": "visible"}
    assert first["request"]["response"] == {"kind": "text"}
    assert first["response"]["content"] == "visible [REDACTED] reply"
    assert json.loads(lines[1])["agent"] == "character"


async def test_tail_is_bounded_newest_last_and_skips_corrupt_lines(tmp_path: Path) -> None:
    store, locks = _store(tmp_path), LockRegistry()
    sink = JournalFactory(recorded_at=lambda: "t").bind(store=store, locks=locks)
    assert await read_tail(TailInput(SID, 5), store=store, locks=locks) == ()
    for turn in range(4):
        await sink.append(SID, _record(turn=turn))
    with store.path(journal_path(SID)).open("ab") as handle:
        handle.write(b"not json\n\n[1]\n")
    await sink.append(SID, _record(turn=9))

    entries = await read_tail(TailInput(SID, 3), store=store, locks=locks)
    # The last 3 nonblank lines are "not json", "[1]" and turn9: undecodable lines still
    # occupy the window, exactly like the source tail reader (slice, then skip).
    assert [entry["turn_number"] for entry in entries] == [9]
    entries = await read_tail(TailInput(SID, 1000), store=store, locks=locks)
    assert [entry["turn_number"] for entry in entries] == [0, 1, 2, 3, 9]
    for bad in (0, 1001):
        with pytest.raises(ValueError):
            await read_tail(TailInput(SID, bad), store=store, locks=locks)


async def test_page_is_exhaustive_and_fails_on_corruption(tmp_path: Path) -> None:
    store, locks = _store(tmp_path), LockRegistry()
    sink = JournalFactory(recorded_at=lambda: "t").bind(store=store, locks=locks)
    empty = await read_page(PageInput(SID, 0, 10), store=store, locks=locks)
    assert empty.entries == () and empty.next_offset is None
    for turn in range(5):
        await sink.append(SID, _record(turn=turn))

    first = await read_page(PageInput(SID, 0, 2), store=store, locks=locks)
    assert [entry["turn_number"] for entry in first.entries] == [0, 1]
    assert first.next_offset == 2
    last = await read_page(PageInput(SID, 4, 2), store=store, locks=locks)
    assert [entry["turn_number"] for entry in last.entries] == [4]
    assert last.next_offset is None
    exact = await read_page(PageInput(SID, 3, 2), store=store, locks=locks)
    assert exact.next_offset is None

    # A torn (unterminated) final append is ignored; a complete invalid line is not.
    with store.path(journal_path(SID)).open("ab") as handle:
        handle.write(b'{"torn":')
    torn = await read_page(PageInput(SID, 0, 1000), store=store, locks=locks)
    assert len(torn.entries) == 5
    with store.path(journal_path(SID)).open("ab") as handle:
        handle.write(b"\n")
    with pytest.raises(JournalCorruptError):
        await read_page(PageInput(SID, 0, 1000), store=store, locks=locks)
    for offset, limit in ((-1, 1), (0, 0), (0, 1001)):
        with pytest.raises(ValueError):
            await read_page(PageInput(SID, offset, limit), store=store, locks=locks)


async def test_invalid_identity_has_no_file_effect(tmp_path: Path) -> None:
    store, locks = _store(tmp_path), LockRegistry()
    sink = JournalFactory(recorded_at=lambda: "t").bind(store=store, locks=locks)
    for bad in ("../escape", "", "a/b"):
        with pytest.raises(ValueError):
            await sink.append(SessionId(bad), _record())
    assert list(store.root.iterdir()) == []


async def test_concurrent_appends_produce_complete_lines(tmp_path: Path) -> None:
    store, locks = _store(tmp_path), LockRegistry()
    sink = JournalFactory(recorded_at=lambda: "t").bind(store=store, locks=locks)
    await asyncio.gather(*(sink.append(SID, _record(turn=turn)) for turn in range(40)))
    page = await read_page(PageInput(SID, 0, 1000), store=store, locks=locks)
    turns = [entry["turn_number"] for entry in page.entries]
    assert len(turns) == 40 and {turn for turn in turns if isinstance(turn, int)} == set(range(40))


async def test_reader_waits_for_journal_lock(tmp_path: Path) -> None:
    store, locks = _store(tmp_path), LockRegistry()
    sink = JournalFactory(recorded_at=lambda: "t").bind(store=store, locks=locks)
    await sink.append(SID, _record())
    async with journal_lock(locks, SID):
        reader = asyncio.create_task(read_tail(TailInput(SID, 10), store=store, locks=locks))
        appender = asyncio.create_task(sink.append(SID, _record(turn=7)))
        await asyncio.sleep(0.01)
        assert not reader.done() and not appender.done()
    assert len(await reader) == 1  # Lock FIFO: reader queued before the appender.
    await appender
    assert len(_lines(store)) == 2


async def test_delete_removes_evidence_and_waits_for_in_progress_append(tmp_path: Path) -> None:
    store, locks = _store(tmp_path), LockRegistry()
    sink = JournalFactory(recorded_at=lambda: "t").bind(store=store, locks=locks)
    store.write_json(f"sessions/{SID}/state.json", {"placeholder": True})
    await sink.append(SID, _record())
    async with journal_lock(locks, SID):
        deleting = asyncio.create_task(delete_session(DeleteInput(SID), store=store, locks=locks))
        await asyncio.sleep(0.01)
        assert not deleting.done()
        assert store.path(journal_path(SID)).exists()
    assert await deleting is True
    assert not store.path(f"sessions/{SID}").exists()
    assert await read_tail(TailInput(SID, 10), store=store, locks=locks) == ()


async def _request_document(record: SanitizedRecord, tmp_path: Path) -> JsonValue:
    """Real append + tail read: the decoder input is exactly what was persisted."""
    store, locks = _store(tmp_path), LockRegistry()
    sink = JournalFactory(recorded_at=lambda: "t").bind(store=store, locks=locks)
    await sink.append(SID, record)
    (line,) = await read_tail(TailInput(SID, 1), store=store, locks=locks)
    return line["request"]


async def test_request_decoder_readmits_persisted_text_and_schema_requests(
    tmp_path: Path,
) -> None:
    text_request = decode_request(DecodeInput(await _request_document(_record(), tmp_path / "a")))
    assert text_request.response == Text()
    assert text_request.messages[0] == Message("system", "effective [REDACTED] — unchanged")
    assert text_request.body == {"nested": [{"text": "[REDACTED]"}]}

    schema = decode_schema({"type": "object", "properties": {}, "additionalProperties": False})
    source = replace(evidence_input(), response=JsonSchema(SchemaName("probe"), schema))
    schema_request = decode_request(
        DecodeInput(await _request_document(preparing.run(source), tmp_path / "b"))
    )
    assert isinstance(schema_request.response, JsonSchema)
    assert schema_request.response.name == "probe"

    bad_documents: tuple[JsonValue, ...] = (None, {}, {"provider": "x"}, [1])
    for bad in bad_documents:
        with pytest.raises(RecordedRequestError):
            decode_request(DecodeInput(bad))
