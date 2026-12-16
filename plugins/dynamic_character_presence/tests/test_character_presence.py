"""`dev.alex-tavern.dynamic-character-presence` in its compiled workspace.

`tools/plugins/cli.py test` runs this file with this plugin and `dev.alex-tavern.scope`
injected into the real core. Turns run through the real HTTP application over a temporary
data root; every model call is answered by a scripted `httpx.MockTransport`, never a
provider. The plugin space (config and journal) is the process-wide host the boot would
configure, installed once per test session on its own temporary root.
"""

import inspect
import json
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.character_presence.contracts import (
    FIELD,
    PLUGIN_ID,
    SETTING,
    Change,
    Proposal,
    Rejected,
    Roster,
    Unchanged,
)
from backend_logic.extensions.character_presence.describe import run as describing
from backend_logic.extensions.character_presence.read import run as reading
from backend_logic.extensions.character_presence.read.contracts import Input as ReadInput
from backend_logic.extensions.character_presence.schema import run as presence_schema

from backend_frontend.http.server import open_app
from backend_logic.plugins.space import run as space
from backend_logic.plugins.space.configure import run as configuring_space
from backend_logic.plugins.space.contracts import SpaceSetup
from backend_logic.roles.director.beat.context import run as context_run
from backend_logic.roles.director.beat.decode import run as decode_run
from backend_logic.roles.director.beat.schema import run as schema_run
from backend_logic.sessions.turn.moods import run as moods_run
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId

ANA, BRUNO, CAIO = ActorId("C1"), ActorId("C2"), ActorId("C3")
IDS = ("C1", "C2", "C3")

START: dict[str, JsonValue] = {
    "characters": {
        "C1": {"mind": {"name": "Ana", "personality": "observant"}, "body": {"name": "Ana"}},
        "C2": {"mind": {"name": "Bruno", "personality": "guarded"}, "body": {"name": "Bruno"}},
        "C3": {"mind": {"name": "Caio", "personality": "restless"}, "body": {"name": "Caio"}},
    },
    "scene": {
        "location": "A harbour tavern",
        "time_of_day": "evening",
        "present_characters": ["C1", "C2", "Player"],
    },
    "controlled_character_id": "C1",
}


# ── Plugin space and settings ───────────────────────────────────────────────


@pytest.fixture(scope="session")
def space_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The boot installs one host per process; so does this suite (same setup is a no-op)."""
    root = tmp_path_factory.mktemp("plugin-space").resolve()
    configuring_space.run(SpaceSetup(data_root=root))
    return root


@pytest.fixture(autouse=True)
def narrator_setting(space_root: Path) -> Iterator[Callable[[bool], None]]:
    def choose(allowed: bool) -> None:
        space.run(PLUGIN_ID).write_config({SETTING: allowed})

    choose(True)
    yield choose
    choose(True)


def journal(space_root: Path) -> list[dict[str, JsonValue]]:
    path = space_root / "plugins" / "events.jsonl"
    if not path.exists():
        return []
    events: list[dict[str, JsonValue]] = []
    for line in path.read_text().splitlines():
        value: JsonValue = json.loads(line)
        assert isinstance(value, dict)
        if value.get("plugin_id") == PLUGIN_ID and str(value.get("event", "")).startswith(
            "presence_update"
        ):
            events.append(value)
    return events


# ── Scripted model ──────────────────────────────────────────────────────────


def _dict(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, dict)
    return value


def _list(value: JsonValue) -> list[JsonValue]:
    assert isinstance(value, list)
    return value


@dataclass
class Call:
    schema_name: str
    schema: dict[str, JsonValue]
    text: str


@dataclass
class Model:
    """Answers each structured call by schema name; the Director by a per-call script."""

    director: list[JsonValue] = field(default_factory=list)
    speakers: list[JsonValue] = field(default_factory=lambda: ["Bruno"])
    invent: bool = False
    calls: list[Call] = field(default_factory=list)

    def directors(self) -> list[Call]:
        return [call for call in self.calls if call.schema_name == "narrator_turn"]

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = _dict(json.loads(request.content.decode()))
        response_format = _dict(body["response_format"])
        json_schema = _dict(response_format["json_schema"])
        name, schema = json_schema["name"], _dict(json_schema["schema"])
        assert isinstance(name, str)
        text = "\n".join(str(_dict(item)["content"]) for item in _list(body["messages"]))
        self.calls.append(Call(name, schema, text))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(self.answer(name, schema))}}]},
        )

    def answer(self, name: str, schema: dict[str, JsonValue]) -> JsonValue:
        if name == "narrator_turn":
            presence = self.director.pop(0) if self.director else None
            return director_payload(schema, presence, self.speakers, invent=self.invent)
        if name == "perspective_identity":
            people = _dict(_dict(schema["properties"])["people"])
            refs = _list(_dict(_dict(_dict(people["items"])["properties"])["actor_ref"])["enum"])
            return {"people": [{"actor_ref": r, "known_name": r, "reference": r} for r in refs]}
        if name == "prose_narration":
            return {"narration": "The tavern door swings and the room takes notice."}
        if name == "character_response":
            return {"speech": "Evening.", "thought": "Keep calm.", "action_intent": None}
        raise AssertionError(f"unexpected model call {name}")


def director_payload(
    schema: dict[str, JsonValue],
    presence: JsonValue,
    speakers: list[JsonValue],
    *,
    invent: bool,
) -> JsonValue:
    """A minimal admissible beat; `presence_update` when offered (or `invent`ed anyway)."""
    properties = _dict(schema["properties"])
    physical = _dict(_dict(properties["physical_proposal"])["properties"])
    revision = _list(_dict(physical["base_revision"])["enum"])[0]
    front_revision = _list(_dict(physical["base_front_revision"])["enum"])[0]
    payload: dict[str, JsonValue] = {
        "scene_blocking": {
            "character_zones": {},
            "action_location": "tavern main hall",
            "spatial_constraints": [],
            "destination_reachable_this_beat": True,
        },
        "next_speakers": list(speakers),
        "perception_events": [
            {
                "event_kind": "observation",
                "subject_id": "Narrator",
                "content": "The tavern door swings open.",
                "witness_ids": ["Ana", "Bruno"],
            }
        ],
        "scene_update": None,
        "mood_updates": None,
        "physical_proposal": {
            "base_revision": revision,
            "base_front_revision": front_revision,
            "owner_front": None,
            "consulted_refs": [],
            "reads": [],
            "registrations": [],
            "transitions": [],
            "body_updates": [],
        },
        "zone_moves": None,
        "zone_link_updates": None,
        "decision_requests": [],
        "decision_responses": [],
        "time_skip_ticks": 0,
        "time_skip_summary": "",
        "manifested_event_index": None,
    }
    if FIELD in properties or invent:
        payload[FIELD] = presence
    return payload


@asynccontextmanager
async def served(
    data_root: Path, model: Model
) -> AsyncIterator[tuple[httpx.AsyncClient, dict[str, str]]]:
    def client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(model.handle))

    async with (
        open_app(data_root=data_root, client_factory=client) as app,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t"
        ) as api,
    ):
        token = (await api.get("/bootstrap")).json()["access_token"]
        assert isinstance(token, str)
        yield api, {"X-Tavern-Token": token}


async def start(api: httpx.AsyncClient, headers: dict[str, str]) -> str:
    response = await api.post("/session/start", json=START, headers=headers)
    assert response.status_code == 200, response.text
    session_id = response.json()["session_id"]
    assert isinstance(session_id, str)
    return session_id


async def present(api: httpx.AsyncClient, session_id: str) -> list[JsonValue]:
    setup = _dict((await api.get(f"/session/{session_id}/setup")).json())
    return _list(_dict(setup["scene"])["present_characters"])


async def turn(api: httpx.AsyncClient, headers: dict[str, str], session_id: str) -> httpx.Response:
    return await api.post(
        f"/session/{session_id}/turn", json={"speech": "Who is there?"}, headers=headers
    )


def assert_no_ids(text: str) -> None:
    for identity in IDS:
        assert identity not in text


# ── Wiring ──────────────────────────────────────────────────────────────────


def test_every_seam_is_wrapped_by_this_plugin() -> None:
    for module in (context_run, schema_run, decode_run, moods_run):
        prefix = module.__name__.removesuffix(".run")
        assert module.run.__module__ == f"{prefix}.run__wrap__character_presence"
    assert inspect.iscoroutinefunction(moods_run.run)


# ── Pure stages ─────────────────────────────────────────────────────────────

ROSTER = Roster(present=((ANA, "Ana"), (BRUNO, "Bruno")), absent=((CAIO, "Caio"),))


def test_context_line_and_schema_carry_public_names_only_and_single_out_nobody() -> None:
    line = describing.run(ROSTER)
    assert "In the scene now: Ana, Bruno." in line
    assert "able to arrive: Caio." in line
    assert_no_ids(line)
    for marker in ("Player", "controlled", "you", "user"):
        assert marker not in line

    schema = presence_schema.run(ROSTER)
    assert_no_ids(json.dumps(schema))
    properties = _dict(schema["properties"])
    assert _dict(_dict(properties["arrivals"])["items"])["enum"] == ["Caio"]
    assert _dict(_dict(properties["departures"])["items"])["enum"] == ["Ana", "Bruno"]
    assert schema["additionalProperties"] is False

    nobody_absent = presence_schema.run(Roster(present=ROSTER.present, absent=()))
    assert _dict(_dict(nobody_absent["properties"])["arrivals"])["maxItems"] == 0


def test_read_resolves_names_to_ids_and_refuses_anything_else() -> None:
    def read(value: JsonValue) -> Proposal:
        return reading.run(ReadInput(value, ROSTER))

    assert read(None) == Unchanged()
    assert read({"arrivals": [], "departures": []}) == Unchanged()
    assert read({"arrivals": ["Caio"], "departures": ["Bruno"]}) == Change((CAIO,), (BRUNO,))
    refused: tuple[JsonValue, ...] = (
        {"arrivals": ["Caio", "Caio"], "departures": []},
        {"arrivals": ["Bruno"], "departures": []},
        {"arrivals": [], "departures": ["Caio"]},
        {"arrivals": [], "departures": ["C2"]},
        {"arrivals": [1], "departures": []},
        {"arrivals": []},
        "Caio",
    )
    for value in refused:
        assert isinstance(read(value), Rejected)


# ── Turns over HTTP ─────────────────────────────────────────────────────────


async def test_director_brings_a_character_in_by_public_name(
    tmp_path: Path, space_root: Path
) -> None:
    model = Model(director=[{"arrivals": ["Caio"], "departures": []}])
    async with served(tmp_path / "data", model) as (api, headers):
        session_id = await start(api, headers)
        before = len(journal(space_root))
        response = await turn(api, headers, session_id)
        assert response.status_code == 200, response.text
        assert await present(api, session_id) == ["C1", "C2", "C3", "Player"]

        first = model.directors()[0]
        offered = _dict(_dict(first.schema["properties"])[FIELD])
        assert FIELD in _list(first.schema["required"])
        assert_no_ids(json.dumps(offered))
        assert "PRESENCE: In the scene now: Ana, Bruno." in first.text
        assert "Elsewhere and able to arrive: Caio." in first.text
        line = next(item for item in first.text.splitlines() if "PRESENCE:" in item)
        assert_no_ids(line)

        applied = journal(space_root)[before:]
        assert [event["event"] for event in applied] == ["presence_update_applied"]
        assert _dict(applied[0]["details"])["arrivals"] == ["Caio"]

        # The next turn's Director sees the new presence; Caio may now leave.
        assert (await turn(api, headers, session_id)).status_code == 200
        latest = model.directors()[-1]
        assert "In the scene now: Ana, Bruno, Caio." in latest.text
        assert "Elsewhere and able to arrive: nobody." in latest.text
        departures = _dict(_dict(_dict(latest.schema["properties"])[FIELD])["properties"])
        assert _dict(_dict(departures["departures"])["items"])["enum"] == ["Ana", "Bruno", "Caio"]

        # Turn undo restores each whole step, presence included.
        for expected in (["C1", "C2", "C3", "Player"], ["C1", "C2", "Player"]):
            undone = await api.post(f"/session/{session_id}/undo", headers=headers)
            assert undone.status_code == 200, undone.text
            assert await present(api, session_id) == expected


async def test_refused_proposals_are_journaled_and_the_beat_still_commits(
    tmp_path: Path, space_root: Path
) -> None:
    model = Model(
        director=[
            # The controlled character never leaves; the model is not told why.
            {"arrivals": [], "departures": ["Ana"]},
        ]
    )
    async with served(tmp_path / "data", model) as (api, headers):
        session_id = await start(api, headers)
        before = len(journal(space_root))
        response = await turn(api, headers, session_id)
        assert response.status_code == 200, response.text
        assert await present(api, session_id) == ["C1", "C2", "Player"]
        refused = journal(space_root)[before:]
        assert [event["event"] for event in refused] == ["presence_update_rejected"]
        assert _dict(refused[0]["details"])["reason"] == (
            "The controlled character must always be present."
        )
        assert_no_ids(json.dumps(refused))
        # Nothing about the refusal (or about who is controlled) reaches the next prompt.
        assert (await turn(api, headers, session_id)).status_code == 200
        assert "In the scene now: Ana, Bruno." in model.directors()[-1].text
        assert "must always be present" not in model.directors()[-1].text

    model = Model(director=[{"arrivals": [], "departures": ["Bruno"]}])
    async with served(tmp_path / "data2", model) as (api, headers):
        session_id = await start(api, headers)
        before = len(journal(space_root))
        response = await turn(api, headers, session_id)
        assert response.status_code == 200, response.text
        # Bruno was routed to speak in this very beat: leaving contradicts it.
        assert await present(api, session_id) == ["C1", "C2", "Player"]
        reasons = [_dict(event["details"])["reason"] for event in journal(space_root)[before:]]
        assert reasons == ["a departure was routed to speak in this beat"]


async def test_a_quiet_character_can_be_sent_away(tmp_path: Path, space_root: Path) -> None:
    model = Model(director=[{"arrivals": [], "departures": ["Bruno"]}], speakers=[])
    async with served(tmp_path / "data", model) as (api, headers):
        session_id = await start(api, headers)
        before = len(journal(space_root))
        response = await turn(api, headers, session_id)
        assert response.status_code == 200, response.text
        assert await present(api, session_id) == ["C1", "Player"]
        applied = journal(space_root)[before:]
        assert [_dict(event["details"])["departures"] for event in applied] == [["Bruno"]]


async def test_setting_off_offers_nothing_and_an_invented_field_fails_the_turn(
    tmp_path: Path, narrator_setting: Callable[[bool], None]
) -> None:
    narrator_setting(False)
    model = Model()
    async with served(tmp_path / "data", model) as (api, headers):
        session_id = await start(api, headers)
        response = await turn(api, headers, session_id)
        assert response.status_code == 200, response.text
        assert model.directors()
        for call in model.directors():
            assert FIELD not in _dict(call.schema["properties"])
            assert "PRESENCE:" not in call.text
        assert await present(api, session_id) == ["C1", "C2", "Player"]

    # The closed core schema refuses the field when this plugin did not offer it.
    model = Model(director=[{"arrivals": ["Caio"], "departures": []}], invent=True)
    async with served(tmp_path / "data2", model) as (api, headers):
        session_id = await start(api, headers)
        response = await turn(api, headers, session_id)
        assert response.status_code >= 500
        assert await present(api, session_id) == ["C1", "C2", "Player"]
