"""HTTP parity, static serving, config redaction, and CRUD tests over open_app."""

import base64
import json
from pathlib import Path
from typing import cast

import httpx
from test_llm_exchange_connections import Bytes

from backend_frontend.http.server import open_app
from backend_logic.storage.files import JsonValue


def _json_reply(payload: JsonValue) -> httpx.Response:
    body: JsonValue = {
        "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
    }
    return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))


def _schema_name(req: httpx.Request) -> str:
    body = cast(dict[str, object], json.loads(req.content.decode()))
    fmt = cast(dict[str, object], body.get("response_format", {}))
    js = cast(dict[str, object], fmt.get("json_schema", {}))
    return str(js.get("name", ""))


def _start_payload() -> dict[str, JsonValue]:
    return {
        "characters": {
            "C1": {
                "mind": {
                    "name": "Ana",
                    "personality": "observant",
                    "knowledge": ["tavern"],
                    "current_mood": "calm",
                },
                "body": {"name": "Ana"},
            },
            "C2": {
                "mind": {
                    "name": "Bruno",
                    "personality": "guarded",
                    "knowledge": ["secret"],
                    "current_mood": "alert",
                },
                "body": {"name": "Bruno"},
            },
        },
        "scene": {
            "location": "Taverna do Porto",
            "time_of_day": "evening",
            "present_characters": ["C1", "C2", "Player"],
            "physical_facts": {"lighting": "candlelight"},
        },
        "controlled_character_id": "C1",
        "narrator_directives": "Keep scenes grounded.",
    }


def _openings_model_transport(req: httpx.Request) -> httpx.Response:
    if _schema_name(req) == "scenario_opening_suggestions":
        return _json_reply(
            {
                "suggestions": [
                    {
                        "event": "Uma rajada de vento abre a porta da taverna.",
                        "conversation_hook": (
                            "Quem estiver perto da entrada tera motivo para comentar."
                        ),
                    },
                    {
                        "event": "Um copo cai e se parte perto do balcao.",
                        "conversation_hook": "Quem notar o barulho tera motivo para comentar.",
                    },
                    {
                        "event": "Passos apressados descem a escada de madeira.",
                        "conversation_hook": "Quem ouvir os passos tera motivo para comentar.",
                    },
                ]
            }
        )
    return httpx.Response(400, json={"error": f"unexpected schema: {_schema_name(req)}"})


def _unused_model_transport(req: httpx.Request) -> httpx.Response:
    return httpx.Response(400, json={"error": f"unexpected model call: {req.url}"})


async def _fetch_token(api: httpx.AsyncClient) -> str:
    resp = await api.get("/bootstrap")
    assert resp.status_code == 200
    token = resp.json().get("access_token")
    assert isinstance(token, str) and token != ""
    return token


async def test_open_app_serves_static_bootstrap_and_secondary_routes(tmp_path: Path) -> None:
    def client_factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(_openings_model_transport))

    async with (
        open_app(data_root=tmp_path, client_factory=client_factory) as app,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as api,
    ):
        index_resp = await api.get("/")
        assert index_resp.status_code == 200
        assert "text/html" in index_resp.headers.get("content-type", "")
        assert "<title>" in index_resp.text

        api_js_resp = await api.get("/api.js")
        assert api_js_resp.status_code == 200
        assert "javascript" in api_js_resp.headers.get("content-type", "")
        assert "/bootstrap" in api_js_resp.text

        bootstrap_resp = await api.get("/bootstrap")
        assert bootstrap_resp.status_code == 200
        bootstrap_data = bootstrap_resp.json()
        assert isinstance(bootstrap_data.get("access_token"), str)
        assert bootstrap_data["access_token"] != ""
        token = bootstrap_data["access_token"]
        auth_headers = {"X-Tavern-Token": token}

        plugins_resp = await api.get("/plugins")
        assert plugins_resp.status_code == 200
        # The original status wire of an unbooted process (test_plugin_routes_* cover more).
        plugins_data = plugins_resp.json()
        assert plugins_data["loaded"] == [] and plugins_data["disabled_for_boot"] == {}
        assert plugins_data["contributions"]["settings"] == []
        assert isinstance(plugins_data["plugins"], list)

        plugin_events_resp = await api.get("/plugins/events")
        assert plugin_events_resp.status_code == 200
        assert isinstance(plugin_events_resp.json(), list)

        started = await api.post("/session/start", json=_start_payload(), headers=auth_headers)
        assert started.status_code == 200
        sid = started.json()["session_id"]

        openings_resp = await api.post(
            f"/session/{sid}/opening-suggestions",
            headers=auth_headers,
        )
        assert openings_resp.status_code == 200
        openings_data = openings_resp.json()
        assert len(openings_data["suggestions"]) == 3

        setup_resp = await api.get(f"/session/{sid}/setup")
        assert setup_resp.status_code == 200
        assert setup_resp.headers.get("cache-control") == "no-store"
        setup_data = setup_resp.json()
        assert "scene" in setup_data
        assert "characters" in setup_data
        assert "history" not in setup_data

        debug_log_resp = await api.get(f"/session/{sid}/debug_log")
        assert debug_log_resp.status_code == 200
        assert debug_log_resp.headers.get("cache-control") == "no-store"
        assert isinstance(debug_log_resp.json(), list)

        missing_setup = await api.get("/session/missing/setup")
        assert missing_setup.status_code == 404

        missing_debug = await api.get("/session/missing/debug_log")
        assert missing_debug.status_code == 404


async def test_config_redaction_and_blank_secret_preservation(tmp_path: Path) -> None:
    def client_factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(_unused_model_transport))

    secret = "sk-super-secret-value"

    async with (
        open_app(data_root=tmp_path, client_factory=client_factory) as app,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as api,
    ):
        token = await _fetch_token(api)
        auth_headers = {"X-Tavern-Token": token}

        initial_resp = await api.get("/config")
        assert initial_resp.status_code == 200
        assert initial_resp.headers.get("cache-control") == "no-store"

        # Source contract: the browser re-submits the public document it read (with
        # *_configured flags) plus the typed secret; blank secrets keep the stored one.
        initial = initial_resp.json()
        assert set(initial["providers"]["deepseek"]) >= {"api_key_configured"}
        assert "api_key" not in initial["providers"]["deepseek"]
        for alias in ("provider", "narrator_min_words", "auto_compaction_enabled"):
            assert alias not in initial
        submitted = json.loads(json.dumps(initial))
        submitted["active_provider"] = "deepseek"
        submitted["providers"]["deepseek"]["api_key"] = secret
        update_resp = await api.put("/config", json=submitted, headers=auth_headers)
        assert update_resp.status_code == 200, update_resp.text
        assert update_resp.headers.get("cache-control") == "no-store"
        assert secret not in update_resp.text
        updated = update_resp.json()
        assert updated["active_provider"] == "deepseek"
        assert updated["providers"]["deepseek"]["api_key_configured"] is True
        assert "api_key" not in updated["providers"]["deepseek"]

        blank = json.loads(json.dumps(updated))
        blank["providers"]["deepseek"]["api_key"] = ""
        blank_resp = await api.put("/config", json=blank, headers=auth_headers)
        assert blank_resp.status_code == 200, blank_resp.text
        assert blank_resp.headers.get("cache-control") == "no-store"
        assert secret not in blank_resp.text

        public_doc_for_errors = (await api.get("/config")).json()
        invalid = await api.put("/config", json={"language": 7}, headers=auth_headers)
        assert invalid.status_code == 422
        assert invalid.json() == {"detail": "language must be a string"}
        bad_count = await api.put(
            "/config",
            json={**public_doc_for_errors, "compaction_keep_recent_turns": 0},
            headers=auth_headers,
        )
        assert bad_count.status_code == 422
        assert bad_count.json() == {
            "detail": "compaction_keep_recent_turns must be a positive integer"
        }

        after_resp = await api.get("/config")
        assert after_resp.status_code == 200
        assert after_resp.headers.get("cache-control") == "no-store"
        assert secret not in after_resp.text
        after_data = after_resp.json()
        assert after_data["providers"]["deepseek"]["api_key_configured"] is True
        assert "api_key" not in after_data["providers"]["deepseek"]


async def test_presets_and_scenarios_http_crud(tmp_path: Path) -> None:
    def client_factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(_unused_model_transport))

    async with (
        open_app(data_root=tmp_path, client_factory=client_factory) as app,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as api,
    ):
        token = await _fetch_token(api)
        auth_headers = {"X-Tavern-Token": token}

        character = {
            "mind": {
                "name": "Hero",
                "personality": "brave and curious",
                "knowledge": ["navigation"],
                "current_mood": "focused",
            },
            "body": {"name": "Hero", "physical_description": "tall", "outfit": "coat"},
        }
        put_preset = await api.put(
            "/presets/hero", json={"character": character}, headers=auth_headers
        )
        assert put_preset.status_code == 200
        created = put_preset.json()
        assert list(created) == [
            "schema_version",
            "preset_name",
            "character",
            "revision",
            "created_at",
            "updated_at",
            "builtin",
            "avatar",
        ]
        assert created["character"] == character
        assert (created["revision"], created["builtin"], created["avatar"]) == (1, False, None)

        conflict = await api.put(
            "/presets/hero", json={"character": character}, headers=auth_headers
        )
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["code"] == "replace_confirmation_required"

        replaced = await api.put(
            "/presets/hero",
            json={"character": character, "expected_revision": 1, "replace": True},
            headers=auth_headers,
        )
        assert replaced.status_code == 200
        assert replaced.json()["revision"] == 2

        list_presets = await api.get("/presets")
        assert list_presets.status_code == 200
        assert list_presets.json()["schema_version"] == 1
        [hero] = [p for p in list_presets.json()["presets"] if p["preset_name"] == "hero"]
        assert hero == {
            "preset_name": "hero",
            "display_name": "Hero",
            "revision": 2,
            "updated_at": replaced.json()["updated_at"],
            "avatar": None,
            "builtin": False,
        }

        get_preset = await api.get("/presets/hero")
        assert get_preset.status_code == 200
        assert get_preset.json() == replaced.json()

        # Source StrictModel bodies reject unknown fields; Field(ge=1) on revisions.
        typo = await api.put(
            "/presets/hero", json={"character": character, "replce": True}, headers=auth_headers
        )
        assert typo.status_code == 422
        zero = await api.put(
            "/presets/hero",
            json={"character": character, "expected_revision": 0, "replace": True},
            headers=auth_headers,
        )
        assert zero.status_code == 422
        lenient = await api.put(
            "/presets/hero",
            json={
                "character": {**character, "unknown": 1},
                "expected_revision": 2,
                "replace": True,
            },
            headers=auth_headers,
        )
        assert lenient.status_code == 200, lenient.text  # CharacterInput is a BaseModel
        assert lenient.json()["revision"] == 3 and lenient.json()["character"] == character
        stale = await api.delete("/presets/hero?expected_revision=1", headers=auth_headers)
        assert stale.status_code == 409
        assert stale.json()["detail"]["code"] == "revision_conflict"
        no_revision = await api.delete("/presets/hero", headers=auth_headers)
        assert no_revision.status_code == 422
        del_preset = await api.delete("/presets/hero?expected_revision=3", headers=auth_headers)
        assert del_preset.status_code == 200
        assert del_preset.json() == {"deleted": True}

        missing_preset = await api.get("/presets/hero")
        assert missing_preset.status_code == 404
        assert missing_preset.json() == {"detail": "Preset not found"}
        missing_delete = await api.delete("/presets/hero?expected_revision=2", headers=auth_headers)
        assert missing_delete.status_code == 404

        put_scenario = await api.put(
            "/scenarios/harbor",
            json={
                "scenario_name": "Harbor Watch",
                "narrator_directives": "Keep atmosphere tense.",
                "controlled_character_id": "C1",
                "characters": _start_payload()["characters"],
                "scene": _start_payload()["scene"],
            },
            headers=auth_headers,
        )
        assert put_scenario.status_code == 200
        assert put_scenario.json() == {"saved": True}

        list_scenarios = await api.get("/scenarios")
        assert list_scenarios.status_code == 200
        assert "harbor" in list_scenarios.json()  # source bare array

        get_scenario = await api.get("/scenarios/harbor")
        assert get_scenario.status_code == 200
        stored = get_scenario.json()
        assert "name" not in stored and stored["scenario_name"] == "Harbor Watch"
        assert stored["characters"]["C1"]["mind"]["name"] == "Ana"

        del_scenario = await api.delete("/scenarios/harbor", headers=auth_headers)
        assert del_scenario.status_code == 200
        assert del_scenario.json() == {"deleted": True}

        missing_scenario = await api.get("/scenarios/harbor")
        assert missing_scenario.status_code == 404


async def test_security_token_and_origin_enforcement(tmp_path: Path) -> None:
    def client_factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(_unused_model_transport))

    async with (
        open_app(data_root=tmp_path, client_factory=client_factory) as app,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as api,
    ):
        token = await _fetch_token(api)

        no_token = await api.post("/session/start", json=_start_payload())
        assert no_token.status_code == 403
        assert no_token.json().get("error") == "forbidden"

        wrong_token = await api.post(
            "/session/start",
            json=_start_payload(),
            headers={"X-Tavern-Token": "wrong-token"},
        )
        assert wrong_token.status_code == 403
        assert wrong_token.json().get("error") == "forbidden"

        evil_origin = await api.post(
            "/session/start",
            json=_start_payload(),
            headers={"X-Tavern-Token": token, "Origin": "https://evil.example"},
        )
        assert evil_origin.status_code == 403
        assert evil_origin.json().get("error") == "forbidden"

        valid_origin = await api.post(
            "/session/start",
            json=_start_payload(),
            headers={"X-Tavern-Token": token, "Origin": "http://127.0.0.1:8000"},
        )
        assert valid_origin.status_code == 200


async def test_http_contract_parity_endpoints(tmp_path: Path) -> None:
    def client_factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(_unused_model_transport))

    async with (
        open_app(data_root=tmp_path, client_factory=client_factory) as app,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as api,
    ):
        token = await _fetch_token(api)
        auth_headers = {"X-Tavern-Token": token}

        config_resp = await api.get("/config")
        assert config_resp.status_code == 200
        config_data = config_resp.json()
        for key in (
            "active_provider",
            "language",
            "compaction_keep_recent_turns",
            "automatic_compaction_enabled",
            "automatic_compaction_threshold_percent",
            "autonomous_burst_max_beats",
            "roteiro_enabled",
            "character_roteiro_alignment_enabled",
        ):
            assert key in config_data
        assert sorted(config_data["providers"].keys()) == ["deepseek", "llama_cpp"]

        defaults_resp = await api.get("/scenario-defaults")
        assert defaults_resp.status_code == 200
        defaults_data = defaults_resp.json()
        assert isinstance(defaults_data.get("scenarios"), list)
        assert len(defaults_data["scenarios"]) > 0
        assert isinstance(defaults_data.get("scenario"), dict)

        commands_resp = await api.get("/commands")
        assert commands_resp.status_code == 200
        assert commands_resp.json() == {"schema_version": 2, "commands": []}

        missing = await api.post(
            "/session/start", json={"scenario_name": "no-such"}, headers=auth_headers
        )
        assert missing.status_code == 404
        assert missing.json() == {"detail": "Scenario 'no-such' not found."}
        stray_link = await api.post(
            "/session/start",
            json={**_start_payload(), "character_preset_ids": {"ghost": "nobody"}},
            headers=auth_headers,
        )
        assert stray_link.status_code == 422
        assert set(stray_link.json()) == {"detail"}

        started = await api.post("/session/start", json=_start_payload(), headers=auth_headers)
        assert started.status_code == 200
        sid = started.json()["session_id"]

        unknown_cmd = await api.post(
            f"/session/{sid}/commands/unknown",
            headers=auth_headers,
        )
        assert unknown_cmd.status_code == 404

        avatars_resp = await api.get(f"/session/{sid}/avatars")
        assert avatars_resp.status_code == 200
        assert avatars_resp.headers.get("cache-control") == "no-store"
        assert avatars_resp.json() == {"avatars": []}

        missing_session_avatar = await api.get(f"/session/{sid}/avatars/C1")
        assert missing_session_avatar.status_code == 404

        missing_preset_avatar = await api.get("/presets/missing/avatar")
        assert missing_preset_avatar.status_code == 404
        assert missing_preset_avatar.json() == {"detail": "Preset avatar not found"}
        character = {"mind": {"name": "Pia", "personality": "calm"}, "body": {"name": "Pia"}}
        # Smallest container the admission accepts: a VP8L header declaring 256x256.
        bits = (255 | (255 << 14)).to_bytes(4, "little")
        chunk = b"VP8L" + (5).to_bytes(4, "little") + b"\x2f" + bits + b"\x00"
        webp = b"RIFF" + (4 + len(chunk)).to_bytes(4, "little") + b"WEBP" + chunk
        with_avatar = await api.put(
            "/presets/portrait",
            json={
                "character": character,
                "avatar": {
                    "media_type": "image/webp",
                    "data_base64": base64.b64encode(webp).decode("ascii"),
                },
            },
            headers=auth_headers,
        )
        assert with_avatar.status_code == 200, with_avatar.text
        avatar_meta = with_avatar.json()["avatar"]
        assert avatar_meta["url"] == "/presets/portrait/avatar?v=1"
        served = await api.get(avatar_meta["url"])
        assert served.status_code == 200 and served.content == webp
        etag = served.headers["etag"]
        assert etag == f'"{avatar_meta["sha256"]}"'
        assert served.headers["cache-control"] == "private, max-age=31536000, immutable"
        revalidated = await api.get(avatar_meta["url"], headers={"If-None-Match": etag})
        assert revalidated.status_code == 304 and revalidated.headers["etag"] == etag

        # The bundled catalog's Experiences were materialized by the first-start bootstrap.
        experiences_resp = await api.get("/experiences")
        assert experiences_resp.status_code == 200
        assert {item["id"] for item in experiences_resp.json()} >= {"before_the_war"}

        catalog_resp = await api.get("/plugins/catalog")
        assert catalog_resp.status_code == 200
        assert catalog_resp.json()["schema_version"] == 1

        compact_resp = await api.post(
            f"/session/{sid}/compact",
            headers={"X-Tavern-Token": token, "Accept": "text/event-stream"},
        )
        assert compact_resp.status_code == 200
        assert compact_resp.headers.get("content-type", "").startswith("text/event-stream")
        data_lines = [
            line[len("data: ") :]
            for line in compact_resp.text.splitlines()
            if line.startswith("data: ")
        ]
        frames = [json.loads(line) for line in data_lines]
        # Measured progress (source _compaction_event_stream): ordered sequence,
        # first `checking`, exactly one terminal frame last, carrying the result.
        assert [frame["sequence"] for frame in frames] == list(range(1, len(frames) + 1))
        assert frames[0]["stage"] == "checking"
        assert frames[-1]["stage"] == "skipped"
        assert frames[-1]["result"]["compacted"] is False
        assert all(frame["stage"] not in {"completed", "skipped"} for frame in frames[:-1])
        assert all(set(frame) >= {"operation_id", "agent", "error_type"} for frame in frames)

        missing_sse = await api.post(
            "/session/nope/compact",
            headers={"X-Tavern-Token": token, "Accept": "text/event-stream"},
        )
        assert missing_sse.status_code == 404
        assert missing_sse.json() == {"detail": "Session not found"}
