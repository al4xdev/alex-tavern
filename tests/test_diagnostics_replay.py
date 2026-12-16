"""Replay children: variant edits, archive selection and the curl transport mechanism."""

import json
import sys
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from test_evidence_journal import _record, _request_document

from backend_logic.llm.evidence.journal.decode.contracts import RecordedRequest
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    Message,
    RequestBody,
    Text,
)
from backend_logic.llm.target.contracts import ApiBase, ModelName
from backend_logic.runtime.config.providers.contracts import ProviderId, TokenCount
from backend_logic.sessions.diagnostics.replay.contracts import ArchivedSource, ReplayError
from backend_logic.sessions.diagnostics.replay.curl import CurlTransport
from backend_logic.sessions.diagnostics.replay.hashing import payload_hash
from backend_logic.sessions.diagnostics.replay.source.contracts import Input as SourceInput
from backend_logic.sessions.diagnostics.replay.source.run import run as select_source
from backend_logic.sessions.diagnostics.replay.variant.contracts import Input as VariantInput
from backend_logic.sessions.diagnostics.replay.variant.run import run as edit_variant
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry

MARKER = "\n\nReturn only one JSON object that conforms exactly to this JSON Schema."


def _recorded(
    *, messages: tuple[Message, ...] | None = None, body: dict[str, JsonValue] | None = None
) -> RecordedRequest:
    chosen = messages or (Message("system", "Be terse." + MARKER), Message("user", "hello"))
    encoded: list[JsonValue] = [{"role": m.role, "content": m.content} for m in chosen]
    return RecordedRequest(
        ProviderId("deepseek"),
        ModelName("model"),
        ApiBase("https://fixture.invalid"),
        False,
        AbsoluteEndpoint("https://fixture.invalid/chat/completions"),
        chosen,
        RequestBody(
            body if body is not None else {"model": "model", "messages": encoded, "max_tokens": 64}
        ),
        TokenCount(64),
        "json",
        Text(),
    )


def _variant(
    recorded: RecordedRequest,
    *,
    append: str = "",
    old: str = "",
    new: str = "",
    tokens: int = 0,
) -> VariantInput:
    return VariantInput(recorded, append, old, new, tokens)


def test_unedited_variant_preserves_recorded_body_and_budget() -> None:
    recorded = _recorded()
    variant = edit_variant(_variant(recorded))
    assert variant.body == recorded.body and variant.body is not recorded.body
    assert variant.messages == recorded.messages and variant.output_tokens == 64


def test_append_and_replace_edit_only_the_instruction_body() -> None:
    recorded = _recorded()
    snapshot = json.dumps(recorded.body)
    variant = edit_variant(_variant(recorded, append="PROBE", old="terse", new="brief"))
    system = variant.messages[0]
    assert isinstance(system, Message)
    assert system.content == "Be brief.\nPROBE\n" + MARKER
    messages = variant.body["messages"]
    assert isinstance(messages, list) and messages[0] == {
        "role": "system",
        "content": system.content,
    }
    assert json.dumps(recorded.body) == snapshot  # source record never aliased/mutated


@pytest.mark.parametrize(
    ("recorded", "edit"),
    [
        (_recorded(), {"new": "x"}),
        (_recorded(), {"old": "absent"}),
        (_recorded(messages=(Message("system", "a a"), Message("user", "u"))), {"old": "a"}),
        (
            _recorded(messages=(Message("system", "a"), Message("developer", "b"))),
            {"append": "x"},
        ),
        (_recorded(body={"model": "model", "messages": [], "max_tokens": 64}), {"append": "x"}),
        (
            _recorded(body={"model": "model", "max_tokens": 1, "max_output_tokens": 1}),
            {"tokens": 10},
        ),
    ],
)
def test_ambiguous_or_invalid_edits_are_refused(
    recorded: RecordedRequest, edit: dict[str, str | int]
) -> None:
    append, old, new, tokens = (
        edit.get("append", ""),
        edit.get("old", ""),
        edit.get("new", ""),
        edit.get("tokens", 0),
    )
    assert isinstance(append, str) and isinstance(old, str) and isinstance(new, str)
    assert isinstance(tokens, int)
    with pytest.raises(ReplayError):
        edit_variant(_variant(recorded, append=append, old=old, new=new, tokens=tokens))


def test_budget_override_updates_body_and_effective_budget() -> None:
    variant = edit_variant(_variant(_recorded(), tokens=1000))
    assert variant.body["max_tokens"] == 1000 and variant.output_tokens == 1000
    with pytest.raises(ReplayError):
        edit_variant(_variant(replace(_recorded(), output_tokens=TokenCount(0))))


async def test_archive_source_requires_matching_selector_and_hash(tmp_path: Path) -> None:
    request = await _request_document(_record(agent="director", turn=3), tmp_path / "doc")
    assert isinstance(request, dict)
    digest = payload_hash(request["body"])
    root = tmp_path / "data"
    root.mkdir()
    store, locks = FileStore(root), LockRegistry()

    def selector(
        archive: ArchivedSource, *, agent: str = "director", occurrence: int = -1
    ) -> SourceInput:
        return SourceInput(SessionId("target"), agent, None, occurrence, archive)

    archive = ArchivedSource("exported", "director", 3, request, digest)
    source = await select_source(selector(archive), store=store, locks=locks)
    assert (source.kind, source.session_id, source.turn_number) == ("archive", "exported", 3)
    assert source.payload_sha256 == digest

    for bad in (
        selector(replace(archive, payload_sha256="0" * 64)),
        selector(archive, agent="character"),
        selector(archive, occurrence=0),
        selector(replace(archive, request={"body": request["body"]})),
    ):
        with pytest.raises(ReplayError):
            await select_source(bad, store=store, locks=locks)


def _fake_curl(tmp_path: Path, *, stdout: str, code: int) -> tuple[str, Path]:
    captured = tmp_path / "config.txt"
    script = tmp_path / "fake-curl"
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        f"open({str(captured)!r}, 'w').write(sys.stdin.read())\n"
        f"sys.stdout.write({stdout!r})\n"
        f"sys.exit({code})\n"
    )
    script.chmod(0o700)
    return str(script), captured


async def test_curl_transport_sends_fixed_config_and_parses_status(tmp_path: Path) -> None:
    executable, captured = _fake_curl(tmp_path, stdout='{"ok": true}\n201', code=0)
    transport = CurlTransport(executable=executable, max_time_seconds=5.0, capture_bytes=65536)
    async with httpx.AsyncClient(transport=transport) as client:
        response = await client.post(
            "https://fixture.invalid/chat",
            json={"messages": [{"role": "user", "content": 'quote " and\nnewline'}]},
            headers={"Authorization": "Bearer grant"},
        )
    assert response.status_code == 201 and response.json() == {"ok": True}
    config = captured.read_text()
    assert 'url = "https://fixture.invalid/chat"' in config
    assert 'header = "authorization: Bearer grant"' in config
    assert "max-redirs = 0" in config and 'noproxy = "*"' in config
    assert "content-length" not in config.lower() and "host:" not in config.lower()
    assert '\\"' in config and "\\n" in config  # data quoted, never a raw newline


@pytest.mark.parametrize(("stdout", "code"), [("{}\n200", 7), ("no status", 0)])
async def test_curl_transport_failures_are_transport_errors(
    tmp_path: Path, stdout: str, code: int
) -> None:
    executable, _captured = _fake_curl(tmp_path, stdout=stdout, code=code)
    transport = CurlTransport(executable=executable, max_time_seconds=5.0, capture_bytes=65536)
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(httpx.TransportError):
            await client.post("https://fixture.invalid/chat", json={})
