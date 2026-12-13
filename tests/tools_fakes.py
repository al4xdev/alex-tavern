"""Shared offline fakes for the owner-tool tests: a schema-routed fake model and paths.

The fake answers the application's real structured requests by schema name, reusing
the coherent Ana/Bruno fixtures of the HTTP adapter tests; it never touches a network.
"""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import playtest_harness
from fastapi import FastAPI
from test_http_adapter import (
    _json_reply,
    _narrator_payload,
    _perspective_reply,
    _schema_name,
    _start_payload,
)
from tool_evidence import admit_json

from backend_frontend.http.server import open_app
from backend_logic.storage.files import JsonValue

BRUNO_SPEECH = "Boa noite, Ana. A chave ORQUIDEA-741 fica comigo."


def start_body() -> dict[str, JsonValue]:
    return _start_payload()


def _enum_value(properties: JsonValue, key: str) -> JsonValue:
    field = properties.get(key) if isinstance(properties, dict) else None
    values = field.get("enum") if isinstance(field, dict) else None
    return values[0] if isinstance(values, list) and values else 0


def _narrator_with_current_revisions(request: httpx.Request) -> JsonValue:
    """The fixed Director beat, bound to the revisions the request schema pins."""
    body = admit_json(json.loads(request.content.decode()))
    schema: JsonValue = None
    if isinstance(body, dict):
        response_format = body.get("response_format")
        envelope = response_format.get("json_schema") if isinstance(response_format, dict) else None
        schema = envelope.get("schema") if isinstance(envelope, dict) else None
    properties = schema.get("properties") if isinstance(schema, dict) else None
    proposal = properties.get("physical_proposal") if isinstance(properties, dict) else None
    proposal_properties = proposal.get("properties") if isinstance(proposal, dict) else None
    payload = _narrator_payload()
    proposal_value = payload.get("physical_proposal") if isinstance(payload, dict) else None
    if isinstance(payload, dict) and isinstance(proposal_value, dict):
        physical = dict(proposal_value)
        for key in ("base_revision", "base_front_revision"):
            physical[key] = _enum_value(proposal_properties, key)
        payload["physical_proposal"] = physical
    return payload


# Distinct lines per call: the roles' repetition guards drop a verbatim repeat.
_LINES = (
    BRUNO_SPEECH,
    "Lembro sim: a chave era ORQUIDEA-741.",
    "A noite vai longa, Ana.",
    "Continue, estou atento.",
    "O fogo ainda aquece a sala.",
    "Diga o que precisa, Ana.",
)
_SCENES = (
    "Ana acena discretamente para Bruno na taverna.",
    "O fogo estala enquanto Bruno se aproxima do balcao.",
    "Uma corrente de ar atravessa a porta entreaberta.",
    "Copos tilintam no fundo da sala cheia de fumaca.",
    "Bruno apoia o cotovelo na madeira gasta do balcao.",
    "A chuva bate de leve nas janelas da taverna.",
)


def fake_model_reply(request: httpx.Request, *, call: int = 0) -> httpx.Response:
    schema = _schema_name(request)
    if schema == "perspective_identity":
        return _perspective_reply(request)
    if schema == "narrator_turn":
        return _json_reply(_narrator_with_current_revisions(request))
    if schema == "prose_narration":
        return _json_reply({"narration": _SCENES[call % len(_SCENES)]})
    if schema == "character_response":
        return _json_reply(
            {
                "speech": _LINES[call % len(_LINES)],
                "thought": "Ela parece cansada.",
                "action_intent": None,
            }
        )
    if schema == "character_move_suggestions":
        return _json_reply(
            {
                "suggestions": [
                    {"speech": "Vamos conversar.", "thought": "Calma.", "action_intent": None},
                    {"speech": "Que noite fria.", "thought": "Testo.", "action_intent": None},
                    {"speech": "", "thought": "Observo.", "action_intent": "Olha a porta"},
                ]
            }
        )
    if schema == "world_summary":
        return _json_reply({"summary": "Ana e Bruno conversaram na taverna."})
    body: JsonValue = {"error": f"unexpected schema {schema}"}
    return httpx.Response(400, content=json.dumps(body).encode())


def fake_model_client() -> httpx.AsyncClient:
    """One client per runtime; its replies advance through the distinct lines in order."""
    calls: dict[str, int] = {}

    def reply(request: httpx.Request) -> httpx.Response:
        schema = _schema_name(request)
        calls[schema] = calls.get(schema, -1) + 1
        return fake_model_reply(request, call=calls[schema])

    return httpx.AsyncClient(transport=httpx.MockTransport(reply))


@asynccontextmanager
async def fake_app(
    data_root: Path, client_factory: Callable[[], httpx.AsyncClient] = fake_model_client
) -> AsyncIterator[FastAPI]:
    """The real application over an isolated root: unbooted plugins, injected model client."""
    data_root.mkdir(parents=True, exist_ok=True)
    async with open_app(
        data_root=data_root,
        client_factory=client_factory,
        environment=playtest_harness.NoPluginEnvironment(),
    ) as app:
        yield app


def asgi_client(app: FastAPI, base_url: str = "http://app.invalid") -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base_url)


async def save_scenario(client: httpx.AsyncClient, name: str) -> None:
    """Store the Ana/Bruno cast as presets and a user scenario through the catalog routes."""
    token = (await client.get("/bootstrap")).json()["access_token"]
    headers = {"X-Tavern-Token": token}
    body = start_body()
    characters = body["characters"]
    assert isinstance(characters, dict)
    links: dict[str, JsonValue] = {}
    for actor_id, character in characters.items():
        preset = f"{name}-{actor_id.lower()}"
        saved = await client.put(
            f"/presets/{preset}", json={"character": character}, headers=headers
        )
        assert saved.status_code == 200, saved.text
        links[actor_id] = preset
    scenario: dict[str, JsonValue] = {
        key: value for key, value in body.items() if key != "characters"
    }
    scenario["character_preset_ids"] = links
    response = await client.put(f"/scenarios/{name}", json=scenario, headers=headers)
    assert response.status_code == 200, response.text
