"""Command routes over the real application (`open_app`), with the registry seam replaced the
way a plugin wrap replaces it. Wire as the source `src/main.py` 632-660."""

import json
from pathlib import Path

import httpx
import pytest
from test_commands_catalog import descriptor, install
from test_http_parity_and_server import _fetch_token, _start_payload, _unused_model_transport

from backend_frontend.http.server import open_app
from backend_logic.commands.contracts import (
    Command,
    CommandContext,
    CommandError,
    CommandRequest,
)
from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(_unused_model_transport))


async def test_empty_registry_answers_exactly_as_before(tmp_path: Path) -> None:
    async with (
        open_app(data_root=tmp_path, client_factory=_client) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as api,
    ):
        headers = {"X-Tavern-Token": await _fetch_token(api)}
        started = await api.post("/session/start", json=_start_payload(), headers=headers)
        sid = started.json()["session_id"]

        listed = await api.get("/commands")
        with_body = await api.post(
            f"/session/{sid}/commands/parity-missing", json={}, headers=headers
        )
        without_body = await api.post(f"/session/{sid}/commands/parity-missing", headers=headers)

    assert (listed.status_code, listed.json()) == (200, {"schema_version": 2, "commands": []})
    expected = {
        "detail": {
            "code": "command_not_found",
            "message": "Command /parity-missing is not available.",
            "field": None,
        }
    }
    assert (with_body.status_code, with_body.json()) == (404, expected)
    assert (without_body.status_code, without_body.json()) == (404, expected)


async def test_catalog_and_execution_wire(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def convert(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
        if request.values["source"] == "fail":
            raise RuntimeError("converter crashed")
        if request.values["source"] == "refuse":
            raise CommandError("unsupported", "Unsupported source.", field="source")
        return {"preset_name": request.values["source"].title(), "turn": context.turn_number}

    install(
        monkeypatch,
        Command(
            PluginId("dev.example.convert"), "Converter", "1.2.3", descriptor("convert"), convert
        ),
    )
    async with (
        open_app(data_root=tmp_path, client_factory=_client) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as api,
    ):
        headers = {"X-Tavern-Token": await _fetch_token(api)}
        sid = (await api.post("/session/start", json=_start_payload(), headers=headers)).json()[
            "session_id"
        ]

        async def call(body: JsonValue, session: str = sid) -> httpx.Response:
            return await api.post(
                f"/session/{session}/commands/convert", json=body, headers=headers
            )

        listed = await api.get("/commands")
        done = await call({"values": {"source": " lyra "}})
        no_session = await call({"values": {}}, session="nobody")
        unknown_value = await call({"values": {"nope": "x"}})
        refused = await call({"values": {"source": "refuse"}})
        crashed = await call({"values": {"source": "fail"}})
        extra = await call({"values": {}, "extra": True})
        no_token = await api.post(f"/session/{sid}/commands/convert", json={})

    assert listed.json() == {
        "schema_version": 2,
        "commands": [
            {
                "name": "convert",
                "title": {"en": "Convert", "pt-BR": "Converter"},
                "summary": {
                    "en": "Turn a card into a preset.",
                    "pt-BR": "Transforma um card em preset.",
                },
                "icon": "wand",
                "aliases": {"en": [], "pt-BR": []},
                "keywords": {"en": ["card"], "pt-BR": ["cartao"]},
                "inputs": [
                    {
                        "name": "source",
                        "type": "textarea",
                        "required": False,
                        "label": {"en": "Source", "pt-BR": "Fonte"},
                        "hint": {"en": "Paste it.", "pt-BR": "Cole."},
                    },
                    {
                        "name": "card",
                        "type": "file",
                        "required": False,
                        "label": {"en": "Card", "pt-BR": "Card"},
                        "hint": {"en": "PNG or JSON.", "pt-BR": "PNG or JSON."},
                        "accept": ["image/png", ".json"],
                        "max_bytes": 4096,
                    },
                ],
                "result_kind": "core/character-preset-draft",
                "plugin_id": "dev.example.convert",
                "plugin_name": "Converter",
                "plugin_version": "1.2.3",
            }
        ],
    }
    assert done.status_code == 200
    envelope = done.json()
    assert envelope == {
        "status": "ok",
        "operation_id": envelope["operation_id"],
        "command": "convert",
        "plugin_id": "dev.example.convert",
        "plugin_version": "1.2.3",
        "result_kind": "core/character-preset-draft",
        "result": {"preset_name": "Lyra", "turn": 1},
    }
    assert (no_session.status_code, no_session.json()["detail"]["code"]) == (
        404,
        "session_not_found",
    )
    assert (unknown_value.status_code, unknown_value.json()) == (
        422,
        {
            "detail": {
                "code": "unknown_value",
                "message": "The command contains an unknown value.",
                "field": None,
            }
        },
    )
    assert (refused.status_code, refused.json()["detail"]) == (
        422,
        {"code": "unsupported", "message": "Unsupported source.", "field": "source"},
    )
    assert (crashed.status_code, crashed.json()) == (
        500,
        {"detail": {"code": "command_failed", "message": "converter crashed"}},
    )
    assert extra.status_code == 422  # strict body, rejected before the command runs
    assert no_token.status_code == 403

    journal = [
        json.loads(line)
        for line in (tmp_path / "sessions" / sid / "debug.jsonl").read_text().splitlines()
    ]
    kinds = {"command_input", "command_result"}
    commands = [line for line in journal if line.get("agent") in kinds]
    statuses = [(line["agent"], line.get("status")) for line in commands]
    assert statuses == [
        ("command_input", None),
        ("command_result", "ok"),
        ("command_input", None),
        ("command_result", "error"),
        ("command_input", None),
        ("command_result", "error"),
        ("command_input", None),
        ("command_result", "error"),
    ]
    assert " lyra " not in json.dumps(commands)
