"""Use the retained UI validator, not a Python copy of its allowlist."""

import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from reader_projection_fakes import projection_case, textless_projection_case
from session_state_fakes import install_decoder

from backend_frontend.sessions.reader.encode import encode
from backend_logic.presentation.contracts import OutputContext, OutputTexts
from backend_logic.sessions.reader.read.run import run
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class IdentityFilter:
    async def filter(self, initial: OutputTexts, *, context: OutputContext) -> OutputTexts:
        assert context.state.session_id == "alpha" and context.turn_number == 2
        return initial


@pytest.mark.parametrize("recordless", [False, True])
async def test_real_wire_encoder_reaches_unmodified_ui_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recordless: bool
) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    sample = (
        textless_projection_case("recordless")
        if recordless
        else projection_case("alpha", 3, "Eu vi café.")
    )
    store.write_json("sessions/alpha/state.json", sample.canonical.document)
    install_decoder(monkeypatch, (sample.canonical,), locks, asyncio.Event())

    # All projection/receipt policies are real; only canonical decoding remains finite.
    projected = await run(
        SessionId("alpha"),
        store=store,
        locks=locks,
        output_filter=IdentityFilter(),
        new_operation_id=lambda: "operation",
    )
    wire = encode(projected)
    # schema33 changes canonical history, not the existing reader row/wire schema.
    if recordless:
        assert wire["history"] == []
    else:
        assert wire["history"][0]["content"] == "Eu vi café."
        assert wire["history"][0]["speakerRoutingId"] == "C1"
    assert wire["pendingDecisions"][0]["sourceRefs"] == ["A knock at the harbor."]
    assert wire["events"][0]["sourceFront"] is None
    assert wire["canUndo"] is True and wire["compactionDepth"] == 0
    javascript = """
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
globalThis.window = { location: { protocol: 'http:' } };
globalThis.fetch = async () => { throw new Error('Unexpected network access'); };
const { validateReaderState, readerActorIndex, explicitDecisionId } =
    await import(pathToFileURL(process.argv[1]).href);
const dto = JSON.parse(readFileSync(0, 'utf8'));
if (validateReaderState(dto) !== dto) throw new Error('Validator replaced the document');
if (readerActorIndex(dto).C2.label !== 'an unfamiliar person') throw new Error('Actor boundary');
if (explicitDecisionId(dto.pendingDecisions, 'decision0') !== 'decision0') {
    throw new Error('Decision');
}
for (const bad of [
    { ...dto, characters: {} },
    (() => { const value = { ...dto, pending_decisions: dto.pendingDecisions };
             delete value.pendingDecisions; return value; })(),
]) {
    let rejected = false;
    try { validateReaderState(bad); } catch { rejected = true; }
    if (!rejected) throw new Error('Canonical/renamed field unexpectedly accepted');
}
process.stdout.write('reader-wire-ok');
"""
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            javascript,
            str(root / "backend_frontend/static/api.js"),
        ],
        input=json.dumps(wire, ensure_ascii=False),
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "reader-wire-ok"
    wire["scene"]["present_characters"].clear()
    wire["events"][0]["audienceNames"].clear()
    wire["pendingDecisions"][0]["sourceRefs"].clear()
    assert projected.scene.present_characters == ["Ada", "an unfamiliar person"]
    assert projected.events[0].audience_names == ["Ada"]
    assert projected.pending_decisions[0].source_refs == ["A knock at the harbor."]
