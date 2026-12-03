"""Run the scripted parity scenarios against one backend (ref or D) and capture evidence.

Every scenario gets its own fresh backend process and data root, so its config
(`config.json`, written before boot) is the only thing that enables optional
machinery: D/.dumps/parity/runs/<run>/<scenario>/{http.jsonl,llm.jsonl,...}.
Both backends get the same pre-written data root (config.json + ref's first-boot
marker) and the same HTTP inputs; only values the backend itself returned (session
ids, revisions) are threaded back into later requests.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from jsonvalue import Json, JsonObject, dumps, get_object, get_str, load_object, loads
from runlock import runs_lock

HERE = Path(__file__).resolve().parent
D_ROOT = HERE.parent.parent
REF_ROOT = D_ROOT / ".dumps" / "parity" / "ref"
RUNS = D_ROOT / ".dumps" / "parity" / "runs"
ASSETS = D_ROOT / "backend_logic" / "assets"

CONTROLLED = "C1"  # Thorn in thorn-lyra, Link in turma-dos-portais-pt.


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


def wait_http(url: str, *, seconds: float, process: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"process exited ({process.returncode}) before {url} came up")
        try:
            if httpx.get(url, timeout=1.0).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"timeout waiting for {url}")


def merge(base: JsonObject, override: JsonObject) -> JsonObject:
    merged: JsonObject = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = merge(current, value)
        else:
            merged[key] = value
    return merged


def config_document(api_base: str, overrides: JsonObject) -> JsonObject:
    """Ref config schema v2 (src/config.py DEFAULT_CONFIG) with harness choices.

    Base deviations from defaults, applied identically to both sides:
    - providers.llama_cpp.api_base -> the fake LLM;
    - auto_event_enabled false: ref rolls random.Random(f"{session_id}:{turn}")
      (src/drive.py:50) and session ids are uuid4 (src/store/sessions.py:27), so a
      probability strictly between 0 and 1 fires nondeterministically. Scenarios that
      exercise auto events set base=max=1.0 instead: roll in [0,1) < 1.0 always fires,
      which is deterministic from outside;
    - compaction_keep_recent_turns 1: the default 200 leaves nothing to compact.
    Per-scenario overrides are deep-merged on top (listed in each Scenario).
    """
    base: JsonObject = {
        "schema_version": 2,
        "active_provider": "llama_cpp",
        "language": "Portuguese",
        "compaction_keep_recent_turns": 1,
        "automatic_compaction_enabled": False,
        "automatic_compaction_threshold_percent": 80,
        "auto_event_enabled": False,
        "auto_event_base_probability": 0.05,
        "auto_event_growth_per_quiet_turn": 0.12,
        "auto_event_max_probability": 0.85,
        "autonomous_burst_max_beats": 6,
        "roteiro_enabled": False,
        "character_roteiro_alignment_enabled": False,
        "providers": {
            "llama_cpp": {
                "api_base": api_base,
                "model": "",
                "context_max": 98304,
                "max_tokens_narrator": 24576,
                "narrator_min_words": 150,
                "character_max_sentences": 3,
                "max_tokens_character": 12288,
                "summarizer_max_tokens": 2048,
                "llm_timeout_seconds": 60.0,
            }
        },
    }
    return merge(base, overrides)


def scenario_asset(name: str) -> JsonObject:
    return load_object(ASSETS / "scenarios" / f"{name}.json")


def preset_character(preset_name: str) -> JsonObject:
    preset = load_object(ASSETS / "characters" / f"{preset_name}.json")
    character = get_object(preset, "character")
    if character is None:
        raise ValueError(f"preset {preset_name} has no character")
    return character


def browser_start_payload(
    scenario_name: str,
    *,
    present: list[str] | None = None,
    zones: JsonObject | None = None,
    positions: JsonObject | None = None,
) -> JsonObject:
    """What the ref (and D) setup.js `collect()` + scenario_name sends for a builtin.

    `present`/`zones`/`positions` model the setup-screen edits a user can make
    before starting (presence checkboxes, zone editor); they are identical inputs on
    both sides.
    """
    scenario = scenario_asset(scenario_name)
    presets = get_object(scenario, "character_preset_ids") or {}
    characters: JsonObject = {}
    for cid, preset_name in presets.items():
        if not isinstance(preset_name, str):
            raise ValueError("preset id must be a string")
        characters[cid] = preset_character(preset_name)
    scene = get_object(scenario, "scene") or {}
    return {
        "controlled_character_id": CONTROLLED,
        "narrator_directives": get_str(scenario, "narrator_directives") or "",
        "characters": characters,
        "character_preset_ids": presets,
        "physical_entities": scenario.get("physical_entities", []),
        "scene": {
            "location": scene.get("location", ""),
            "time_of_day": scene.get("time_of_day", ""),
            "present_characters": [*present]
            if present is not None
            else scene.get("present_characters", []),
            "physical_facts": scene.get("physical_facts", {}),
            "zones": zones if zones is not None else scene.get("zones", {}),
            "positions": positions if positions is not None else scene.get("positions", {}),
        },
        "scenario_name": scenario_name,
    }


def flat_start_payload(browser: JsonObject) -> JsonObject:
    """Harness adaptation to D's flat CharacterSpecBody, used ONLY if the browser
    payload is rejected, so later steps can still be compared."""
    flat: JsonObject = {}
    characters = get_object(browser, "characters") or {}
    for cid, character in characters.items():
        mind = get_object(character, "mind") or {}
        body = get_object(character, "body") or {}
        flat[cid] = {
            "name": mind.get("name", ""),
            "personality": mind.get("personality", ""),
            "knowledge": mind.get("knowledge", []),
            "current_mood": mind.get("current_mood", "neutral"),
            "physical_description": body.get("physical_description", ""),
            "outfit": body.get("outfit", ""),
        }
    adapted: JsonObject = {key: value for key, value in browser.items() if key != "characters"}
    adapted["characters"] = flat
    scenario_name = get_str(browser, "scenario_name")
    if scenario_name is not None:
        adapted["scenario_source_id"] = scenario_name
    return adapted


def synthetic_webp_256() -> str:
    """Smallest container ref admits as a 256x256 avatar (RIFF/WEBP + VP8X chunk;
    ref src/store/presets.py:89-140 checks container, length and dimensions only)."""
    width_minus_one = (255).to_bytes(3, "little")
    payload = b"\x00\x00\x00\x00" + width_minus_one + width_minus_one
    chunk = b"VP8X" + len(payload).to_bytes(4, "little") + payload
    body = b"WEBP" + chunk
    data = b"RIFF" + len(body).to_bytes(4, "little") + body
    return base64.b64encode(data).decode("ascii")


def parse_sse(text: str) -> list[Json]:
    """SSE frames -> [{"event", "data"}]; keepalive comments are dropped (timing)."""
    events: list[Json] = []
    for frame in text.replace("\r\n", "\n").split("\n\n"):
        name = "message"
        data_lines: list[str] = []
        for line in frame.split("\n"):
            if line.startswith("event:"):
                name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].lstrip())
        if not data_lines:
            continue
        raw = "\n".join(data_lines)
        try:
            data: Json = loads(raw)
        except ValueError:
            data = raw
        events.append({"event": name, "data": data})
    return events


@dataclass
class Driver:
    side: str
    base: str
    fake: str
    out: Path
    prefix: str
    token: str = ""
    records: list[JsonObject] = field(default_factory=list)
    # No keep-alive: after an unhandled 500 the server may drop the connection, and a
    # reused socket would turn the NEXT step into a spurious connection reset.
    client: httpx.Client = field(
        default_factory=lambda: httpx.Client(
            timeout=300.0, limits=httpx.Limits(max_keepalive_connections=0)
        )
    )

    def call(
        self,
        step: str,
        method: str,
        path: str,
        body: Json = None,
        *,
        accept: str = "application/json",
    ) -> JsonObject:
        step = f"{self.prefix}{step}"
        self.client.post(f"{self.fake}/__step", json={"step": step})
        headers = {"Accept": accept}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["x-tavern-token"] = self.token
        started = time.monotonic()
        content_type = ""
        parsed: Json
        try:
            response = self.client.request(
                method,
                f"{self.base}{path}",
                headers=headers,
                content=None if body is None else dumps(body).encode(),
            )
            status = response.status_code
            content_type = response.headers.get("content-type", "").split(";")[0].strip()
            kind = "json"
            if content_type == "text/event-stream":
                kind = "sse"
                parsed = parse_sse(response.text)
            elif content_type.startswith("image/") or content_type == "application/octet-stream":
                kind = "binary"
                # Bytes are compared by digest/size, never stored as evidence.
                parsed = {
                    "sha256": hashlib.sha256(response.content).hexdigest(),
                    "size": len(response.content),
                }
            else:
                text = response.text
                try:
                    parsed = loads(text)
                except ValueError:
                    kind = "text"
                    parsed = text
        except httpx.HTTPError as exc:
            status = -1
            kind = "error"
            parsed = f"{type(exc).__name__}: {exc}"
        token = get_str(parsed, "access_token") if path == "/bootstrap" else None
        if token is not None:
            # Per-process random secret: keep it in memory only, never in evidence.
            self.token = token
            parsed = {"access_token": "<redacted>"}
        record: JsonObject = {
            "step": step,
            "method": method,
            "path": path,
            "request": body,
            "accept": accept,
            "status": status,
            "content_type": content_type,
            "kind": kind,
            "json": kind in {"json", "sse", "binary"},
            "response": parsed,
            "duration_ms": round((time.monotonic() - started) * 1000),
        }
        self.records.append(record)
        with (self.out / "http.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(dumps(record) + "\n")
        print(f"[{self.side}] {step:34s} {method:6s} {path:52s} -> {status}", flush=True)
        return record


def session_id_of(record: JsonObject) -> str | None:
    response = record["response"]
    sid = get_str(response, "session_id")
    if sid is None:
        sid = get_str(get_object(response, "state"), "session_id")
    return sid


def revision_of(record: JsonObject) -> int:
    """The backend's own current revision, threaded into expected_revision.

    Taken from the same side's GET /setup (ref: canonical game_state_to_dict) or a
    state payload. 0 when absent so the request still goes out and the divergence
    shows up in the response instead of aborting the scenario.
    """
    response = record["response"]
    for holder in (response, get_object(response, "state")):
        if isinstance(holder, dict):
            value = holder.get("revision")
            if isinstance(value, int) and not isinstance(value, bool):
                return value
    return 0


def start_session(driver: Driver, browser: JsonObject) -> str | None:
    start = driver.call("start", "POST", "/session/start", browser)
    sid = session_id_of(start) if start["status"] == 200 else None
    if sid is None:
        start = driver.call(
            "start_adapted_flat", "POST", "/session/start", flat_start_payload(browser)
        )
        sid = session_id_of(start) if start["status"] == 200 else None
    if sid is None:
        driver.call("sessions_after_failed_start", "GET", "/sessions")
    return sid


def open_service(driver: Driver) -> None:
    driver.call("bootstrap", "GET", "/bootstrap")
    driver.call("health", "GET", "/health")


# ── core: the original thorn-lyra walk (step names kept unprefixed) ─────────────


def script_core(driver: Driver) -> None:
    open_service(driver)
    driver.call("config_get_initial", "GET", "/config")
    driver.call("scenarios_list", "GET", "/scenarios")
    driver.call("scenario_defaults", "GET", "/scenario-defaults?name=thorn-lyra")

    sid = start_session(driver, browser_start_payload("thorn-lyra"))
    if sid is None:
        return
    s = f"/session/{sid}"
    driver.call("state_initial", "GET", f"{s}/state")
    driver.call("opening_suggestions", "POST", f"{s}/opening-suggestions")
    driver.call(
        "turn1_public_speech",
        "POST",
        f"{s}/turn",
        {
            "speech": "Lyra, that medallion is humming again. Put it away before someone notices.",
            "thought": "If the barkeep sees it, we are both dead by morning.",
        },
    )
    driver.call(
        "turn2_whisper",
        "POST",
        f"{s}/turn",
        {"speech": "Do not trust the barkeep. He sold out the Guard.", "audience": ["C2"]},
    )
    driver.call(
        "turn3_action",
        "POST",
        f"{s}/turn",
        {"action": "Thorn rests a hand on his sword hilt and walks toward the bar."},
    )
    driver.call("suggest", "POST", f"{s}/suggest")
    driver.call("state_after_turns", "GET", f"{s}/state")
    driver.call("history_after_turns", "GET", f"{s}/history")
    driver.call("undo", "POST", f"{s}/undo")
    driver.call("state_after_undo", "GET", f"{s}/state")
    fork = driver.call("fork", "POST", f"{s}/fork")
    fork_id = session_id_of(fork) if fork["status"] == 200 else None
    if fork_id is not None:
        driver.call("fork_state", "GET", f"/session/{fork_id}/state")
    driver.call("compact", "POST", f"{s}/compact")
    driver.call("state_after_compact", "GET", f"{s}/state")
    driver.call("history_after_compact", "GET", f"{s}/history")
    driver.call("restore_compaction", "POST", f"{s}/restore_compaction")
    driver.call("history_after_restore", "GET", f"{s}/history")
    driver.call("setup_get", "GET", f"{s}/setup")
    driver.call("config_get_final", "GET", "/config")
    driver.call("sessions_before_delete", "GET", "/sessions")
    if fork_id is not None:
        driver.call("delete_fork", "DELETE", f"/session/{fork_id}")
    driver.call("delete", "DELETE", s)
    driver.call("state_after_delete", "GET", f"{s}/state")
    driver.call("sessions_after_delete", "GET", "/sessions")


# ── catalog: presets/scenarios CRUD, defaults, commands, avatars, config PUT ────


def script_catalog(driver: Driver) -> None:
    open_service(driver)
    driver.call("commands_list", "GET", "/commands")
    driver.call("presets_list_initial", "GET", "/presets")
    driver.call("preset_get_builtin", "GET", "/presets/thorn-lyra-c2")
    driver.call("preset_avatar_builtin", "GET", "/presets/thorn-lyra-c2/avatar")
    driver.call("preset_get_missing", "GET", "/presets/parity-nobody")

    mage = preset_character("thorn-lyra-c2")
    mind = get_object(mage, "mind") or {}
    body = get_object(mage, "body") or {}
    renamed: JsonObject = {
        "mind": {**mind, "name": "Mirelle"},
        "body": {**body, "name": "Mirelle"},
    }
    avatar: JsonObject = {"media_type": "image/webp", "data_base64": synthetic_webp_256()}
    driver.call(
        "preset_put_create", "PUT", "/presets/parity-mage", {"character": renamed, "avatar": avatar}
    )
    driver.call("preset_put_conflict", "PUT", "/presets/parity-mage", {"character": renamed})
    driver.call("preset_get_created", "GET", "/presets/parity-mage")
    driver.call("preset_avatar_created", "GET", "/presets/parity-mage/avatar")
    driver.call(
        "preset_put_bad_avatar",
        "PUT",
        "/presets/parity-bad",
        {"character": renamed, "avatar": {"media_type": "image/webp", "data_base64": "AAAA"}},
    )
    driver.call(
        "preset_put_builtin",
        "PUT",
        "/presets/thorn-lyra-c2",
        {"character": renamed, "replace": True, "expected_revision": 1},
    )
    driver.call("presets_list_after_create", "GET", "/presets")

    user_scenario: JsonObject = {
        "controlled_character_id": CONTROLLED,
        "narrator_directives": "Cena curta de teste de paridade.",
        "character_preset_ids": {"C1": "thorn-lyra-c1", "C2": "parity-mage"},
        "scene": {
            "location": "Old Mork's tavern, back room",
            "time_of_day": "midnight",
            "present_characters": ["C1", "C2", "Player"],
            "physical_facts": {"door": "the back door is barred"},
            "zones": {},
            "positions": {},
        },
    }
    driver.call("scenarios_list_initial", "GET", "/scenarios")
    driver.call("scenario_put", "PUT", "/scenarios/parity-scene", user_scenario)
    driver.call(
        "scenario_put_duplicate_presets",
        "PUT",
        "/scenarios/parity-dup",
        {**user_scenario, "character_preset_ids": {"C1": "parity-mage", "C2": "parity-mage"}},
    )
    driver.call("scenarios_list_after_put", "GET", "/scenarios")
    driver.call("scenario_get", "GET", "/scenarios/parity-scene")
    driver.call("scenario_get_builtin_name", "GET", "/scenarios/thorn-lyra")

    driver.call("scenario_defaults_unnamed", "GET", "/scenario-defaults")
    for path in sorted((ASSETS / "scenarios").glob("*.json")):
        driver.call(f"scenario_defaults.{path.stem}", "GET", f"/scenario-defaults?name={path.stem}")
    driver.call("scenario_defaults_missing", "GET", "/scenario-defaults?name=parity-nowhere")

    # Start purely from the saved user scenario: the backend loads the linked presets.
    start = driver.call(
        "start_from_user_scenario", "POST", "/session/start", {"scenario_name": "parity-scene"}
    )
    sid = session_id_of(start) if start["status"] == 200 else None
    if sid is not None:
        s = f"/session/{sid}"
        driver.call("avatars_list", "GET", f"{s}/avatars")
        driver.call("avatar_c2", "GET", f"{s}/avatars/C2")
        driver.call("avatar_c1_no_avatar", "GET", f"{s}/avatars/C1")
        driver.call("avatar_unknown_actor", "GET", f"{s}/avatars/C9")
        driver.call("commands_execute_missing", "POST", f"{s}/commands/parity-missing", {})
        driver.call("delete_session", "DELETE", s)

    driver.call("scenario_delete", "DELETE", "/scenarios/parity-scene")
    driver.call("scenario_delete_missing", "DELETE", "/scenarios/parity-scene")
    driver.call("scenario_get_deleted", "GET", "/scenarios/parity-scene")

    driver.call("preset_delete_stale", "DELETE", "/presets/parity-mage?expected_revision=7")
    driver.call("preset_delete", "DELETE", "/presets/parity-mage?expected_revision=1")
    driver.call("preset_get_deleted", "GET", "/presets/parity-mage")
    driver.call("presets_list_final", "GET", "/presets")

    config = driver.call("config_get_before_put", "GET", "/config")
    submitted = config["response"]
    if isinstance(submitted, dict):
        driver.call("config_put", "PUT", "/config", merge(submitted, {"language": "English"}))
        driver.call("config_put_invalid", "PUT", "/config", merge(submitted, {"language": 7}))
        driver.call("config_get_after_put", "GET", "/config")


# ── turma: 4 present of 21, zones/clusters, presence, setup PUT, burst, events, SSE ─


# Ref's wire contract: present_characters ends with exactly one "Player" sentinel
# (ref src/models.py:513); the browser sends the scenario's list, which carries it.
TURMA_PRESENT = ["C1", "C2", "C3", "C4", "Player"]
TURMA_ZONES: JsonObject = {
    "centro do salão": ["mesa de seleção"],
    "mesa de seleção": ["centro do salão"],
    "arquibancada": [],
}
TURMA_POSITIONS: JsonObject = {
    "C1": "centro do salão",
    "C2": "centro do salão",
    "C3": "mesa de seleção",
    "C4": "arquibancada",
}


def script_turma(driver: Driver) -> None:
    open_service(driver)
    browser = browser_start_payload(
        "turma-dos-portais-pt",
        present=TURMA_PRESENT,
        zones=TURMA_ZONES,
        positions=TURMA_POSITIONS,
    )
    sid = start_session(driver, browser)
    if sid is None:
        return
    s = f"/session/{sid}"
    driver.call("state_initial", "GET", f"{s}/state")
    driver.call("avatars_list", "GET", f"{s}/avatars")
    driver.call(
        "turn1_public_speech",
        "POST",
        f"{s}/turn",
        {"speech": "Asword, se nos chamarem juntos, fique do meu lado e não provoque ninguém."},
    )
    driver.call(
        "turn2_whisper",
        "POST",
        f"{s}/turn",
        {
            "speech": "Mirella está olhando para as placas viradas. Ela sabe de algo.",
            "audience": ["C2"],
        },
    )
    driver.call("turn3_skip_auto_event", "POST", f"{s}/turn", {"skip": True})
    driver.call(
        "turn4_manual_event",
        "POST",
        f"{s}/turn",
        {"event": "O estandarte do rank D se solta e cai diante do primeiro arco."},
    )
    driver.call(
        "turn5_skip_invalid_with_speech", "POST", f"{s}/turn", {"skip": True, "speech": "x"}
    )
    driver.call("state_after_turns", "GET", f"{s}/state")
    driver.call("history_after_turns", "GET", f"{s}/history")

    setup = driver.call("setup_before_presence", "GET", f"{s}/setup")
    revision = revision_of(setup)
    driver.call(
        "presence_remove_c4",
        "POST",
        f"{s}/presence",
        {"present_characters": ["C1", "C2", "C3", "Player"], "expected_revision": revision},
    )
    setup = driver.call("setup_after_remove", "GET", f"{s}/setup")
    revision = revision_of(setup)
    driver.call(
        "presence_add_c5",
        "POST",
        f"{s}/presence",
        {"present_characters": ["C1", "C2", "C3", "C5", "Player"], "expected_revision": revision},
    )
    driver.call(
        "presence_stale_revision",
        "POST",
        f"{s}/presence",
        {"present_characters": ["C1", "C2", "Player"], "expected_revision": revision},
    )
    driver.call(
        "presence_without_controlled",
        "POST",
        f"{s}/presence",
        {"present_characters": ["C2", "C3", "Player"], "expected_revision": revision + 1},
    )
    driver.call("state_after_presence", "GET", f"{s}/state")
    driver.call("presence_undo_1", "POST", f"{s}/presence/undo")
    driver.call("presence_undo_2", "POST", f"{s}/presence/undo")
    driver.call("presence_undo_empty", "POST", f"{s}/presence/undo")
    setup = driver.call("setup_after_presence_undo", "GET", f"{s}/setup")
    revision = revision_of(setup)

    scene = get_object(browser, "scene") or {}
    driver.call(
        "setup_put",
        "PUT",
        f"{s}/setup",
        {
            "controlled_character_id": CONTROLLED,
            "characters": browser.get("characters", {}),
            "character_preset_ids": browser.get("character_preset_ids", {}),
            "narrator_directives": "Mantenha o foco na cerimônia de seleção.",
            "scene": {**scene, "time_of_day": "fim da manhã da cerimônia"},
            "expected_revision": revision,
        },
    )
    driver.call(
        "setup_put_stale",
        "PUT",
        f"{s}/setup",
        {
            "controlled_character_id": CONTROLLED,
            "characters": browser.get("characters", {}),
            "scene": scene,
            "expected_revision": revision,
        },
    )
    driver.call("setup_after_put", "GET", f"{s}/setup")
    driver.call(
        "turn6_after_setup",
        "POST",
        f"{s}/turn",
        {"speech": "Professores, quando as placas serão reveladas?"},
    )
    driver.call("compact_sse", "POST", f"{s}/compact", accept="text/event-stream")
    driver.call("compact_sse_nothing_left", "POST", f"{s}/compact", accept="text/event-stream")
    driver.call(
        "compact_sse_missing_session",
        "POST",
        "/session/parity-missing/compact",
        accept="text/event-stream",
    )
    driver.call("history_after_compact", "GET", f"{s}/history")
    driver.call("state_final", "GET", f"{s}/state")
    driver.call("delete", "DELETE", s)


# ── roteiro: global roteiro + fronts + character alignment on thorn-lyra ────────


def script_roteiro(driver: Driver) -> None:
    open_service(driver)
    sid = start_session(driver, browser_start_payload("thorn-lyra"))
    if sid is None:
        return
    s = f"/session/{sid}"
    driver.call(
        "turn1_public_speech",
        "POST",
        f"{s}/turn",
        {"speech": "Lyra, we leave for the ruins at dawn. Tonight we find out who hired us."},
    )
    driver.call("setup_after_turn1", "GET", f"{s}/setup")
    driver.call(
        "turn2_action",
        "POST",
        f"{s}/turn",
        {"action": "Thorn unfolds the stained map across the table."},
    )
    driver.call("turn3_skip", "POST", f"{s}/turn", {"skip": True})
    driver.call(
        "turn4_manual_event",
        "POST",
        f"{s}/turn",
        {"event": "A hooded courier pushes through the crowd toward their table."},
    )
    driver.call("setup_final", "GET", f"{s}/setup")
    driver.call("history_final", "GET", f"{s}/history")
    driver.call("undo", "POST", f"{s}/undo")
    driver.call("setup_after_undo", "GET", f"{s}/setup")
    driver.call("delete", "DELETE", s)


# ── longrun: enough public turns to trigger the perspective memory revision ────


LONG_LINES = [
    "Lyra, the rain has not stopped since noon.",
    "Did you see the man with the grey cloak by the door?",
    "We still owe the barkeep for last night.",
    "Your staff is glowing again, cover it.",
    "Tell me what the medallion showed you yesterday.",
    "I counted three guards outside, maybe four.",
    "If they come for us, we take the back stairs.",
    "Drink your cider, it is getting cold.",
    "Someone left a coin with a tower mark on our table.",
    "The tower mark again. That cannot be chance.",
    "We should write to the Guard captain tonight.",
    "No, you are right. Nobody in the Guard can be trusted now.",
    "Let us sleep in shifts. I take the first watch.",
    "Wake me if the medallion changes color.",
    "The rain finally stopped. Listen to how quiet it is.",
    "Someone is walking on the roof. Do you hear it?",
    "Only a cat. My nerves are worse than I thought.",
    "Tell me about the mages' tower, it will keep me awake.",
    "You left because of boredom? I left because of a funeral.",
    "My brother. Another night, maybe.",
    "Dawn is close. Pack the medallion in the lead box.",
    "We take the north road and avoid the forest.",
]


def script_longrun(driver: Driver) -> None:
    open_service(driver)
    sid = start_session(driver, browser_start_payload("thorn-lyra"))
    if sid is None:
        return
    s = f"/session/{sid}"
    for index, line in enumerate(LONG_LINES, start=1):
        driver.call(f"turn{index:02d}", "POST", f"{s}/turn", {"speech": line})
    driver.call("setup_final", "GET", f"{s}/setup")
    driver.call("history_final", "GET", f"{s}/history")
    driver.call("delete", "DELETE", s)


# ── autocompact: automatic compaction threshold under the turn lock ────────────


def script_autocompact(driver: Driver) -> None:
    open_service(driver)
    sid = start_session(driver, browser_start_payload("thorn-lyra"))
    if sid is None:
        return
    s = f"/session/{sid}"
    driver.call("turn1", "POST", f"{s}/turn", {"speech": "Lyra, keep your voice down."})
    driver.call("turn2", "POST", f"{s}/turn", {"speech": "The barkeep is listening to us."})
    driver.call("turn3", "POST", f"{s}/turn", {"action": "Thorn pays and stands up."})
    driver.call("history_final", "GET", f"{s}/history")
    driver.call("setup_final", "GET", f"{s}/setup")
    driver.call("undo", "POST", f"{s}/undo")
    driver.call("history_after_undo", "GET", f"{s}/history")
    driver.call("restore_compaction", "POST", f"{s}/restore_compaction")
    driver.call("history_after_restore", "GET", f"{s}/history")
    driver.call("delete", "DELETE", s)


@dataclass(frozen=True)
class Scenario:
    name: str
    script: Callable[[Driver], None]
    config: JsonObject
    summary: str


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        "core", script_core, {}, "thorn-lyra walk: turns, whisper, suggest, undo, fork, compact"
    ),
    Scenario(
        "catalog",
        script_catalog,
        {},
        "presets/scenarios CRUD, scenario-defaults per builtin, commands, avatars, config PUT",
    ),
    Scenario(
        "turma",
        script_turma,
        {
            "autonomous_burst_max_beats": 3,
            "auto_event_enabled": True,
            "auto_event_base_probability": 1.0,
            "auto_event_growth_per_quiet_turn": 0.0,
            "auto_event_max_probability": 1.0,
        },
        "turma-dos-portais-pt, 4 present/21, zones; auto event (p=1), burst 3, manual event, "
        "presence add/remove/undo, setup PUT, SSE compaction",
    ),
    Scenario(
        "roteiro",
        script_roteiro,
        {
            "roteiro_enabled": True,
            "character_roteiro_alignment_enabled": True,
            "autonomous_burst_max_beats": 3,
        },
        "roteiro compile/maintain, fronts + scheduler, alignment impulse, skip burst, event",
    ),
    Scenario(
        "longrun",
        script_longrun,
        {},
        "22 public turns: perspective memory revision (D triggers at 12, ref at 20 lines)",
    ),
    Scenario(
        "autocompact",
        script_autocompact,
        {"automatic_compaction_enabled": True, "automatic_compaction_threshold_percent": 1},
        "automatic compaction (threshold 1% of context_max) before each turn",
    ),
)
SCENARIO_NAMES = tuple(scenario.name for scenario in SCENARIOS)


def backend_command(side: str, port: int) -> tuple[list[str], Path]:
    if side == "ref":
        python = REF_ROOT / ".venv" / "bin" / "python"
        args = ["-m", "uvicorn", "src.main:app", "--host", "127.0.0.1", "--port", str(port)]
        return [str(python), *args], REF_ROOT
    python = D_ROOT / ".venv" / "bin" / "python"
    return [str(python), "-m", "backend_frontend.http.server"], D_ROOT


def run_scenario(
    side: str, scenario: Scenario, fixtures: Path, *, discover: bool, run_name: str
) -> None:
    out = RUNS / run_name / scenario.name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    data = out / "data"
    (data / "plugins").mkdir(parents=True)
    llm_port = free_port()
    api_base = f"http://127.0.0.1:{llm_port}/v1"
    document = config_document(api_base, scenario.config)
    (data / "config.json").write_text(dumps(document, indent=2), "utf-8")
    # Ref first boot otherwise syncs the plugin hub from GitHub
    # (src/runtime_bootstrap.py:41-45). The marker makes both sides plugin-free.
    (data / "plugins" / "bootstrap.json").write_text(
        json.dumps({"experience_id": "parity-harness", "applied_at": "1970-01-01T00:00:00+00:00"}),
        "utf-8",
    )
    env = dict(os.environ)
    env.update(
        {
            "ROLEPLAY_DATA_DIR": str(data),
            # Belt and braces: any non-loopback HTTP(S) goes to a dead proxy.
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "ALL_PROXY": "http://127.0.0.1:9",
            "NO_PROXY": "127.0.0.1,localhost",
            "PYTHONHASHSEED": "0",
        }
    )
    fake_proc = subprocess.Popen(
        [
            sys.executable,
            str(HERE / "fake_llm.py"),
            "--port",
            str(llm_port),
            "--log",
            str(out / "llm.jsonl"),
            "--fixtures",
            str(fixtures),
            *(["--discover"] if discover else []),
        ],
        stdout=(out / "fake_llm.stdout").open("wb"),
        stderr=(out / "fake_llm.stderr").open("wb"),
        env=env,
    )
    port = free_port()
    command, cwd = backend_command(side, port)
    env_backend = dict(env)
    env_backend.update({"HOST": "127.0.0.1", "PORT": str(port)})
    backend = subprocess.Popen(
        command,
        cwd=cwd,
        stdout=(out / "backend.stdout").open("wb"),
        stderr=(out / "backend.stderr").open("wb"),
        env=env_backend,
    )
    prefix = "" if scenario.name == "core" else f"{scenario.name}."
    try:
        wait_http(f"http://127.0.0.1:{llm_port}/__health", seconds=15, process=fake_proc)
        try:
            wait_http(f"http://127.0.0.1:{port}/health", seconds=60, process=backend)
        except RuntimeError as exc:
            # A backend that cannot boot (e.g. mid-edit import error) is a recorded
            # result for this scenario, not a harness abort: later scenarios still run.
            tail = (out / "backend.stderr").read_text("utf-8", errors="replace")
            record: JsonObject = {
                "step": f"{prefix}backend_boot",
                "method": "BOOT",
                "path": "",
                "request": None,
                "accept": "",
                "status": -1,
                "content_type": "",
                "kind": "error",
                "json": False,
                "response": f"{exc}\n" + "\n".join(tail.splitlines()[-6:]),
                "duration_ms": 0,
            }
            with (out / "http.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(dumps(record) + "\n")
            print(f"[{side}] {scenario.name}: backend did not boot: {exc}", flush=True)
            return
        driver = Driver(
            side=side,
            base=f"http://127.0.0.1:{port}",
            fake=f"http://127.0.0.1:{llm_port}",
            out=out,
            prefix=prefix,
        )
        scenario.script(driver)
    finally:
        for process in (backend, fake_proc):
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


def _main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("sides", nargs="*", default=["ref", "d"], choices=["ref", "d"])
    parser.add_argument("--fixtures", type=Path, default=HERE / "fixtures.json")
    parser.add_argument(
        "--scenario",
        action="append",
        choices=SCENARIO_NAMES,
        help="run only these scenarios (repeatable); default: all",
    )
    parser.add_argument(
        "--discover",
        action="store_true",
        help="authoring aid: synthesize answers for unscripted schemas (not a parity run)",
    )
    parser.add_argument(
        "--suffix", default="", help="run directory suffix, e.g. 2 -> runs/ref2 (controls)"
    )
    args = parser.parse_args()
    sides: list[str] = args.sides
    fixtures: Path = args.fixtures
    chosen: list[str] | None = args.scenario
    discover: bool = args.discover
    suffix: str = args.suffix
    selected = [s for s in SCENARIOS if chosen is None or s.name in chosen]
    for side in sides:
        root = RUNS / f"{side}{suffix}"
        if chosen is None and root.exists():
            # Full run: drop every previous scenario directory (and the pre-scenario
            # flat layout) so compare never reads a stale scenario.
            shutil.rmtree(root)
        for scenario in selected:
            run_scenario(side, scenario, fixtures, discover=discover, run_name=f"{side}{suffix}")


def main() -> None:
    with runs_lock():
        _main()


if __name__ == "__main__":
    main()
