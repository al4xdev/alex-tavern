"""Manual compaction with NO codec substitute: real state/history/checkpoint codecs on disk.

Seeds a schema35 document with the real state encoder, compacts through the real run,
then reads the published state through the real locked read and the checkpoint through
the real checkpoint decoder and admission (the hashes must agree end to end).
"""

from pathlib import Path

import httpx
from test_compaction_manual import SETTINGS, SID, Collector, Log, clock, keep, session
from test_historian_summary import caller, summary
from test_runtime_binding_connections import Store, runtime_for

from backend_logic.sessions.compaction.checkpoint.admit import run as admitting
from backend_logic.sessions.compaction.checkpoint.admit.contracts import Input as AdmitInput
from backend_logic.sessions.compaction.checkpoint.wire import decode_checkpoint
from backend_logic.sessions.compaction.complete.contracts import AfterCommitContext
from backend_logic.sessions.compaction.manual import run as compacting
from backend_logic.sessions.compaction.manual.contracts import Input
from backend_logic.sessions.compaction.prepare.contracts import Compacted
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.encode import run as state_encoding
from backend_logic.sessions.state.history_encode import run as history_encoding
from backend_logic.sessions.state.read import run as reading
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


async def ignore(context: AfterCommitContext) -> None:
    return None


async def test_real_codecs_publish_a_state_and_checkpoint_that_read_back(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir(mode=0o700)
    store, locks = FileStore(tmp_path / "data"), LockRegistry()
    seeded = session(SID)
    store.write_bytes(f"sessions/{SID}/state.json", state_encoding.run(seeded).data)
    sink, log = Collector(), Log()
    transport = httpx.MockTransport(lambda _: summary("NEW SUMMARY"))
    async with httpx.AsyncClient(transport=transport) as client:
        out = await compacting.run(
            Input(SessionId(SID), SETTINGS),
            store=store,
            locks=locks,
            call=caller(runtime_for(Store(tmp_path), client), []),
            before_commit=keep,
            after_commit=ignore,
            log=log,
            encode=history_encoding.run,
            clock=clock,
            sink=sink,
        )
    assert isinstance(out, Compacted) and out.compaction_id == "c000001"
    assert [item.stage for item in sink.events][-3:] == ["checkpointing", "committing", "completed"]

    published = (await reading.run(SessionId(SID), store=store, locks=locks)).state
    assert published is not None and published.revision == seeded.revision + 1
    assert published.story_summary == "NEW SUMMARY"
    assert [item.turn_number for item in published.history.inputs] == [6, 7, 8, 9, 10]

    document = store.read_json(f"sessions/{SID}/backups/compaction.c000001.json")
    checkpoint = decode_checkpoint(document, "checkpoint")
    before = admitting.run(AdmitInput(checkpoint, published.compaction_stack[-1], None))
    # The admitted original is exactly the seeded history: restore would be lossless.
    assert before == seeded.history
    assert checkpoint.before_story_summary == "OLD"
