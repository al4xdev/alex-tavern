"""`dev.alex-tavern.character-converter` in its compiled workspace (scope + model + converter).

The command runs through the real application and command route over a temporary data root;
the model is a mocked transport of the default provider. Card reading and the local
refusals are exercised on their own packages (they never reach the model).
"""

import base64
import json
import struct
import zlib
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.character_converter.contracts import Card
from backend_logic.extensions.character_converter.convert import run as converting
from backend_logic.extensions.character_converter.convert.card import run as reading_card

from backend_frontend.http.server import open_app
from backend_logic.commands.catalog import run as cataloging
from backend_logic.commands.contracts import CommandError, CommandFile, CommandRequest
from backend_logic.commands.registry import run as registering
from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

PLUGIN = PluginId("dev.alex-tavern.character-converter")
PNG = b"\x89PNG\r\n\x1a\n"
# The open session holds other characters; none of their text or ids may reach the prompt.
START: dict[str, JsonValue] = {
    "characters": {
        "C1": {"mind": {"name": "Ana", "personality": "observant"}, "body": {"name": "Ana"}},
        "C2": {
            "mind": {"name": "Bruno", "personality": "secretly a smuggler"},
            "body": {"name": "Bruno"},
        },
    },
    "scene": {
        "location": "A harbour tavern",
        "time_of_day": "evening",
        "present_characters": ["C1", "C2", "Player"],
    },
    "controlled_character_id": "C1",
}


def character(name: str = "Lyra", personality: str = "Observant and guarded.") -> JsonValue:
    return {
        "mind": {
            "name": name,
            "personality": personality,
            "knowledge": ["Lyra knows the northern roads."],
            "current_mood": "cautious",
        },
        "body": {
            "name": name,
            "physical_description": "Lyra has dark curls and grey eyes.",
            "outfit": "Lyra wears a weathered green cloak.",
        },
    }


def _answering(
    answers: list[JsonValue], bodies: list[JsonValue]
) -> Callable[[], httpx.AsyncClient]:
    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content)
        bodies.append(body)
        content = json.dumps(answers.pop(0))
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    def factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handle))

    return factory


@asynccontextmanager
async def session(
    data_root: Path, answers: list[JsonValue], bodies: list[JsonValue]
) -> AsyncIterator[tuple[httpx.AsyncClient, dict[str, str], str]]:
    async with (
        open_app(data_root=data_root, client_factory=_answering(answers, bodies)) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as api,
    ):
        token = (await api.get("/bootstrap")).json()["access_token"]
        headers = {"X-Tavern-Token": token}
        started = await api.post("/session/start", json=START, headers=headers)
        assert started.status_code == 200, started.text
        yield api, headers, started.json()["session_id"]


def _messages(body: JsonValue) -> list[dict[str, JsonValue]]:
    assert isinstance(body, dict)
    messages = body["messages"]
    assert isinstance(messages, list)
    typed: list[dict[str, JsonValue]] = []
    for message in messages:
        assert isinstance(message, dict)
        typed.append(message)
    return typed


def chunk(kind: bytes, data: bytes, *, corrupt: bool = False) -> bytes:
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc ^ int(corrupt))


def card_png(cards: dict[str, JsonValue], *, corrupt: bool = False) -> bytes:
    chunks = [
        chunk(b"tEXt", key.encode() + b"\0" + base64.b64encode(json.dumps(value).encode()))
        for key, value in cards.items()
    ]
    if corrupt:
        chunks[0] = chunk(b"tEXt", chunks[0][8:-4], corrupt=True)
    return PNG + b"".join(chunks) + chunk(b"IEND", b"")


def request(text: str = "", file: CommandFile | None = None, name: str = "lyra") -> CommandRequest:
    return CommandRequest(
        {"preset-name": name, "source-text": text},
        {} if file is None else {"source-file": file},
    )


# Seam and catalog


def test_the_registry_seam_contributes_an_admitted_command() -> None:
    (command,) = registering.run()
    assert command.plugin_id == PLUGIN
    found = cataloging.run().find("convert-character")
    assert found is not None
    assert found.descriptor.result_kind == "core/character-preset-draft"
    assert [item.name for item in found.descriptor.inputs] == [
        "preset-name",
        "source-text",
        "source-file",
    ]
    assert found.descriptor.aliases.pt_br == ("personagem",)


def test_the_contributed_version_is_the_manifest_version() -> None:
    manifest = Path(__file__).resolve().parents[1] / "plugin.json"
    (command,) = registering.run()
    if manifest.is_file():  # the plugin source directory, not the compiled workspace
        assert json.loads(manifest.read_text(encoding="utf-8"))["version"] == (
            command.plugin_version
        )
    assert command.plugin_version == "2.0.0"


# Through the application


async def test_text_is_converted_by_one_model_call_that_sees_only_the_source(
    tmp_path: Path,
) -> None:
    bodies: list[JsonValue] = []
    async with session(tmp_path, [character()], bodies) as (api, headers, session_id):
        listed = (await api.get("/commands")).json()["commands"]
        executed = await api.post(
            f"/session/{session_id}/commands/convert-character",
            json={"values": {"preset-name": "lyra-nightfall", "source-text": " Lyra, a scout. "}},
            headers=headers,
        )

    assert [item["name"] for item in listed] == ["convert-character"]
    assert executed.status_code == 200, executed.text
    assert executed.json()["result"] == {
        "preset_name": "lyra-nightfall",
        "character": character(),
        "source_format": "text",
    }
    (body,) = bodies
    assert isinstance(body, dict) and body["max_tokens"] == 1800
    system, user = _messages(body)[:2]
    assert system["role"] == "system"
    assert user == {
        "role": "user",
        "content": json.dumps({"source_data": {"free_text": "Lyra, a scout."}}),
    }
    sent = json.dumps(body)
    for private in ("Ana", "Bruno", "smuggler", "C1", "C2", session_id):
        assert private not in sent
    events = [
        json.loads(line)
        for line in (tmp_path / "plugins" / "events.jsonl").read_text().splitlines()
    ]
    access = [event for event in events if event["plugin_id"] == PLUGIN]
    assert [event["details"]["schema"] for event in access] == ["character_preset_draft"]


async def test_a_violating_draft_gets_exactly_one_correction(tmp_path: Path) -> None:
    bodies: list[JsonValue] = []
    answers = [character(personality="The User's loyal guide."), character()]
    async with session(tmp_path, answers, bodies) as (api, headers, session_id):
        executed = await api.post(
            f"/session/{session_id}/commands/convert-character",
            json={"values": {"preset-name": "lyra", "source-text": "Lyra serves {{user}}."}},
            headers=headers,
        )

    assert executed.status_code == 200, executed.text
    assert executed.json()["result"]["character"] == character()
    first, second = (_messages(body) for body in bodies)
    assert second[: len(first)] == first
    assistant, correction = second[len(first) :]
    assert assistant["role"] == "assistant"
    assert "The User's loyal guide." in str(assistant["content"])
    assert correction == {
        "role": "user",
        "content": "Correct only these semantic violations: output must not mention User or Player",
    }


async def test_a_draft_still_violating_after_the_correction_is_refused(tmp_path: Path) -> None:
    bodies: list[JsonValue] = []
    answers = [character(name="*Lyra*"), character(name="*Lyra*")]
    async with session(tmp_path, answers, bodies) as (api, headers, session_id):
        executed = await api.post(
            f"/session/{session_id}/commands/convert-character",
            json={"values": {"preset-name": "lyra", "source-text": "Lyra."}},
            headers=headers,
        )

    assert executed.status_code == 422
    detail = executed.json()["detail"]
    assert detail["code"] == "unsafe_conversion_result"
    assert "stage directions" in detail["message"]
    assert len(bodies) == 2


async def test_a_png_card_upload_prefers_ccv3_and_quotes_only_card_fields(tmp_path: Path) -> None:
    png = card_png(
        {
            "chara": {"name": "Old"},
            "ccv3": {
                "spec": "chara_card_v3",
                "spec_version": "3.0",
                "data": {"name": "Lyra", "description": "A scout.", "extensions": {"x": 1}},
            },
        }
    )
    bodies: list[JsonValue] = []
    async with session(tmp_path, [character()], bodies) as (api, headers, session_id):
        executed = await api.post(
            f"/session/{session_id}/commands/convert-character",
            json={
                "values": {"preset-name": "lyra"},
                "files": {
                    "source-file": {
                        "name": "card.png",
                        "media_type": "image/png",
                        "data_base64": base64.b64encode(png).decode(),
                    }
                },
            },
            headers=headers,
        )

    assert executed.status_code == 200, executed.text
    assert executed.json()["result"]["source_format"] == "v3-png-ccv3"
    (body,) = bodies
    assert _messages(body)[1]["content"] == json.dumps(
        {"source_data": {"name": "Lyra", "description": "A scout."}}
    )


# Local reading and refusals (no model, no session)


@pytest.mark.parametrize(
    ("document", "version"),
    [
        ({"name": "Lyra", "description": "A traveler"}, "v1"),
        ({"spec": "chara_card_v2", "spec_version": "2.0", "data": {"name": "Lyra"}}, "v2"),
        ({"spec": "chara_card_v3", "spec_version": "3.0", "data": {"name": "Lyra"}}, "v3"),
    ],
)
def test_json_card_versions(document: JsonValue, version: str) -> None:
    card = reading_card.run(
        CommandFile("lyra.json", "application/json", json.dumps(document).encode())
    )
    assert isinstance(card, Card)
    assert (card.version, card.chunk) == (version, None)
    assert card.fields["name"] == "Lyra"


@pytest.mark.parametrize(
    ("file", "code"),
    [
        (
            CommandFile("avatar.png", "image/png", PNG + chunk(b"IEND", b"")),
            "card_metadata_missing",
        ),
        (
            CommandFile("card.png", "image/png", card_png({"chara": {"name": "L"}}, corrupt=True)),
            "invalid_png_crc",
        ),
        (CommandFile("card.png", "image/png", PNG + b"\0\0"), "invalid_png"),
        (
            CommandFile("card.png", "image/png", card_png({"chara": {"name": "L"}}) + b"x"),
            "invalid_png",
        ),
        (CommandFile("card.webp", "image/webp", b"RIFF"), "unsupported_file"),
        (CommandFile("card.json", "application/json", b"[1]"), "invalid_character_card"),
        (CommandFile("card.json", "application/json", b"{"), "invalid_character_card"),
        (CommandFile("card.json", "application/json", b'{"a": 1}'), "unsupported_character_card"),
        (CommandFile("card.json", "application/json", b'{"name": " "}'), "invalid_character_card"),
        (
            CommandFile("card.json", "application/json", b'{"spec": "chara_card_v2"}'),
            "invalid_character_card",
        ),
    ],
)
def test_unreadable_cards_are_refused_with_a_clear_code(file: CommandFile, code: str) -> None:
    with pytest.raises(CommandError) as refused:
        reading_card.run(file)
    assert refused.value.code == code


@pytest.mark.parametrize(
    ("submitted", "code", "field"),
    [
        (request(), "choose_one_source", None),
        (
            request("Lyra", CommandFile("x.json", "application/json", b'{"name": "L"}')),
            "choose_one_source",
            None,
        ),
        (request("Lyra", name="Lyra Nightfall"), "invalid_preset_name", "preset-name"),
        (request("Lyra", name="-lyra"), "invalid_preset_name", "preset-name"),
    ],
)
async def test_local_refusals_come_before_any_model_call(
    submitted: CommandRequest, code: str, field: str | None
) -> None:
    # Outside an operation a model call would raise ModelInputError, not a CommandError.
    with pytest.raises(CommandError) as refused:
        await converting.run(submitted, plugin_id=PLUGIN)
    assert (refused.value.code, refused.value.field) == (code, field)
