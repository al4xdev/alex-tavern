"""HTTP facade over the application for explicitly selected playtests and replays.

Every operation goes through the application's real HTTP API: the owner of sessions,
locks, provider binding, credentials and the evidence journal. The facade only exports
canonical state (`analysis_state`) and the sanitized journal (`analysis_debug`) of the
sessions it created into a fresh local output directory.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from tool_evidence import EvidenceError, admit_json, decode_state

from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.schema import SESSION_SCHEMA_VERSION
from backend_logic.storage.files import FileStore, JsonValue

ACCESS_TOKEN_HEADER = "X-Tavern-Token"


class PlaytestConfigurationError(ValueError):
    """Raised when a scenario or CLI setting cannot be executed safely."""


def repository_data_dir() -> Path:
    return (Path(__file__).resolve().parents[1] / ".data").resolve()


def assert_safe_output_dir(output_dir: Path) -> None:
    """Keep tool output away from the repository's real persistent data."""
    resolved = output_dir.resolve()
    real = repository_data_dir()
    if resolved == real or real in resolved.parents:
        raise PlaytestConfigurationError(f"Refusing to use real data directory: {resolved}")


def write_text(root: Path, relative: str, content: str) -> None:
    """Publish one report atomically with the storage durability contract."""
    FileStore(root).write_bytes(relative, content.encode("utf-8"))


def validate_app_url(value: str) -> str:
    """Allow explicit deployments, never credentials or redirect destinations."""
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise PlaytestConfigurationError("Invalid app URL") from exc
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or (port is not None and port < 1)
        or any(char.isspace() for char in value)
    ):
        raise PlaytestConfigurationError("App URL must be HTTP(S), without userinfo/query/fragment")
    return value.rstrip("/")


@dataclass(frozen=True)
class AppConfig:
    """Positive allowlist of the app's active provider: never secrets or OAuth grants."""

    provider: str
    model: str
    api_base: str

    def document(self) -> dict[str, JsonValue]:
        return {"provider": self.provider, "model": self.model, "api_base": self.api_base}


@dataclass(frozen=True)
class CanonicalState:
    """The analysis_state document as served, plus its decoded typed state."""

    document: dict[str, JsonValue]
    state: SessionState


class HTTPRunner:
    """Transport session operations to the sole app/plugin/credential owner."""

    def __init__(self, client: httpx.AsyncClient, app_url: str, run_dir: Path) -> None:
        self.client = client
        self.app_url = validate_app_url(app_url)
        assert_safe_output_dir(run_dir)
        self.run_dir = run_dir
        self._token: str | None = None
        self._sessions: set[str] = set()
        self.config: AppConfig | None = None

    async def _request(self, method: str, path: str, payload: JsonValue = None) -> JsonValue:
        headers: dict[str, str] = {}
        if method != "GET":
            if self._token is None:
                raise PlaytestConfigurationError("App bootstrap is required")
            headers[ACCESS_TOKEN_HEADER] = self._token
        try:
            response = await self.client.request(
                method,
                self.app_url + path,
                json=payload if method != "GET" else None,
                headers=headers,
                follow_redirects=False,
            )
        except httpx.HTTPError:
            raise RuntimeError("App HTTP transport failed") from None
        # Do not echo server bodies or transport exceptions: either may contain secrets.
        if response.status_code < 200 or response.status_code >= 300:
            raise RuntimeError(f"App HTTP operation failed ({response.status_code})")
        try:
            result = admit_json(response.json())
        except ValueError, EvidenceError:
            raise RuntimeError("App returned invalid JSON") from None
        if isinstance(result, dict) and result.get("error"):
            raise RuntimeError("App operation returned an error")
        return result

    async def authorize(self) -> None:
        bootstrap = await self._request("GET", "/bootstrap")
        token = bootstrap.get("access_token") if isinstance(bootstrap, dict) else None
        if not isinstance(token, str) or not token or "\n" in token or "\r" in token:
            raise PlaytestConfigurationError("App bootstrap returned no valid access token")
        self._token = token

    async def read_config(self) -> dict[str, JsonValue]:
        config = await self._request("GET", "/config")
        if not isinstance(config, dict):
            raise PlaytestConfigurationError("App returned invalid configuration")
        return config

    async def replace_config(self, document: dict[str, JsonValue]) -> None:
        """Only for an app this tool composed itself (standalone mode); never the owner's."""
        await self._request("PUT", "/config", document)

    async def initialize(self, requested_provider: str | None = None) -> AppConfig:
        if self._token is None:
            await self.authorize()
        config = await self.read_config()
        provider = config.get("active_provider")
        providers = config.get("providers")
        if (
            not isinstance(provider, str)
            or not isinstance(providers, dict)
            or provider not in providers
        ):
            raise PlaytestConfigurationError("App returned invalid provider configuration")
        if requested_provider is not None and requested_provider != provider:
            raise PlaytestConfigurationError("Requested provider is not the app's active provider")
        selected = providers[provider]
        if not isinstance(selected, dict):
            raise PlaytestConfigurationError("App returned invalid active provider")
        model = selected.get("model", "")
        api_base = selected.get("api_base", "")
        self.config = AppConfig(
            provider=provider,
            model=model if isinstance(model, str) else "",
            api_base=api_base if isinstance(api_base, str) and api_base else self.app_url,
        )
        write_text(
            self.run_dir, "app-config.json", json.dumps(self.config.document(), indent=2) + "\n"
        )
        return self.config

    def _session_path(self, session_id: str) -> str:
        if session_id not in self._sessions:
            raise PlaytestConfigurationError("HTTP playtests only access sessions they created")
        return f"/session/{session_id}"

    async def start_session(self, body: dict[str, JsonValue] | None = None) -> str:
        result = await self._request("POST", "/session/start", body or {})
        session_id = result.get("session_id") if isinstance(result, dict) else None
        if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", session_id):
            raise RuntimeError("App returned an invalid session ID")
        if session_id in self._sessions:
            raise RuntimeError("App reused a playtest session ID")
        self._sessions.add(session_id)
        (self.run_dir / "sessions" / session_id).mkdir(parents=True, exist_ok=False)
        return session_id

    async def get_state(self, session_id: str) -> CanonicalState:
        value = await self._request("POST", self._session_path(session_id) + "/analysis_state")
        if not isinstance(value, dict) or value.get("schema_version") != SESSION_SCHEMA_VERSION:
            raise RuntimeError("App returned incompatible canonical state")
        try:
            state = decode_state(value, session_id)
        except ValueError:
            raise RuntimeError("App returned another session's or invalid state") from None
        write_text(
            self.run_dir,
            f"sessions/{session_id}/state.json",
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        )
        return CanonicalState(value, state)

    async def sync_debug(self, session_id: str) -> None:
        records: list[JsonValue] = []
        offset = 0
        while True:
            page = await self._request(
                "POST",
                self._session_path(session_id) + "/analysis_debug",
                {"offset": offset, "limit": 1000},
            )
            entries = page.get("entries") if isinstance(page, dict) else None
            if not isinstance(entries, list) or not all(
                isinstance(record, dict) for record in entries
            ):
                raise RuntimeError("App returned invalid debug records")
            records.extend(entries)
            next_offset = page.get("next_offset") if isinstance(page, dict) else None
            if next_offset is None:
                break
            if (
                type(next_offset) is not int
                or next_offset != offset + len(entries)
                or next_offset <= offset
            ):
                raise RuntimeError("App returned invalid debug pagination")
            offset = next_offset
        write_text(
            self.run_dir,
            f"sessions/{session_id}/debug.jsonl",
            "".join(
                json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
                for record in records
            ),
        )

    async def _operation(
        self, session_id: str, operation: str, payload: JsonValue = None
    ) -> JsonValue:
        try:
            return await self._request(
                "POST", self._session_path(session_id) + "/" + operation, payload
            )
        finally:
            # Failed provider calls are evidence too; never report an empty successful sweep.
            await self.sync_debug(session_id)

    async def player_turn(
        self,
        session_id: str,
        *,
        speech: str,
        thought: str,
        action: str,
        force_speaker: str | None,
        event: str = "",
        skip: bool = False,
        audience: list[str] | None = None,
    ) -> JsonValue:
        body: dict[str, JsonValue] = {
            "speech": speech,
            "thought": thought,
            "action": action,
            "force_speaker": force_speaker,
            "event": event,
            "skip": skip,
        }
        if audience is not None:
            # A list[str] is a JsonValue only element-wise; copy into the JSON type.
            body["audience"] = [str(item) for item in audience]
        return await self._operation(session_id, "turn", body)

    async def suggest_actions(self, session_id: str) -> JsonValue:
        return await self._operation(session_id, "suggest")

    async def compact_session(self, session_id: str) -> JsonValue:
        return await self._operation(session_id, "compact")

    async def restore_last_compaction(self, session_id: str) -> JsonValue:
        return await self._operation(session_id, "restore_compaction")

    async def undo_turn(self, session_id: str) -> JsonValue:
        return await self._operation(session_id, "undo")
