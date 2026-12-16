"""The ChatGPT OAuth manager against a scripted OpenAI: consent, identity, rotation, catalog."""

import asyncio
import base64
import hashlib
import json
import stat
from collections.abc import Callable, Coroutine
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from backend_logic.extensions.codex_oauth.contracts import (
    CATALOG_ENDPOINT,
    DISCOVERY,
    JWKS_ENDPOINT,
    TOKEN_ENDPOINT,
    CatalogRejectedError,
    OAuthError,
)
from backend_logic.extensions.codex_oauth.oauth import callback
from backend_logic.extensions.codex_oauth.oauth.manager import OAuthManager
from openai_fakes import CLIENT, REVOCATION, FakeOpenAI, Seen, discovery, grant, id_token

from backend_logic.storage.files import JsonValue


def run[T](work: Callable[[], Coroutine[None, None, T]]) -> T:
    return asyncio.run(work())


def manager_for(path: Path, openai: FakeOpenAI, flow_lifetime: float = 600) -> OAuthManager:
    return OAuthManager(path, client_factory=openai.client, flow_lifetime=flow_lifetime)


def query_of(started: dict[str, JsonValue]) -> dict[str, str]:
    url = started["authorization_url"]
    assert isinstance(url, str)
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


async def login(
    manager: OAuthManager, openai: FakeOpenAI, *, access: str = "access-1"
) -> dict[str, str]:
    """Consent happens on OpenAI; the test plays the browser's return to the loopback."""
    async with openai.client() as client:
        started = await manager.start(client)
    params = query_of(started)
    openai.script(TOKEN_ENDPOINT, (200, grant(access, "refresh-1", id_token(params["nonce"]))))
    await manager.complete({"state": params["state"], "code": "code-1", "client_id": CLIENT})
    return params


def test_login_exact_pkce_form_verified_identity_restart_and_disconnect(tmp_path: Path) -> None:
    path = tmp_path / "storage" / "oauth.json"
    openai = FakeOpenAI()
    openai.script(REVOCATION, (200, None))

    async def work() -> None:
        manager = manager_for(path, openai)
        params = await login(manager, openai)
        assert params["client_id"] == "dynamic_agent_client"
        assert params["code_challenge_method"] == "S256"
        assert params["agent_name_hint"] == "Alex Tavern"
        assert "id_token_hint" not in params
        redirect = urlsplit(params["redirect_uri"])
        assert redirect.hostname == "127.0.0.1" and redirect.path == "/auth/callback"

        exchange = openai.posts(TOKEN_ENDPOINT)[0].form
        verifier = exchange["code_verifier"]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        assert challenge.decode().rstrip("=") == params["code_challenge"]
        assert exchange == {
            "grant_type": "authorization_code",
            "client_id": CLIENT,
            "code": "code-1",
            "code_verifier": verifier,
            "redirect_uri": params["redirect_uri"],
            "resource": "https://api.openai.com/v1",
        }
        status = await manager.status()
        assert status["connected"] is True and status["subscription_verified"] is False
        assert status["accounts"] == [
            {
                "registration_id": status["active_registration"],
                "label": "ChatGPT 1",
                "email": "owner@example.test",
                "connected": True,
            }
        ]
        assert "access-1" not in json.dumps(status)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700

        restarted = manager_for(path, openai)
        assert (await restarted.status())["connected"] is True
        async with openai.client() as client:
            result = await restarted.disconnect(client)
        assert result == {
            "connected": False,
            "remote_revocation_confirmed": True,
            "detail": None,
        }
        assert openai.posts(REVOCATION)[0].form["token"] == "refresh-1"
        stored = json.loads(path.read_text())
        (record,) = stored["registrations"].values()
        assert record["tokens"] is None and record["client_id"] == CLIENT

    run(work)


@pytest.mark.parametrize(
    "token",
    [
        lambda nonce: id_token("other-nonce"),
        lambda nonce: id_token(nonce, audience="someone-else"),
        lambda nonce: id_token(nonce, issuer="https://evil.example"),
        lambda nonce: id_token(nonce, lifetime=-60),
        lambda nonce: id_token(nonce, kid="unknown-key"),
        lambda nonce: "not.a.jwt",
    ],
)
def test_unverifiable_identity_never_publishes_a_grant(
    tmp_path: Path, token: Callable[[str], str]
) -> None:
    openai = FakeOpenAI()

    async def work() -> None:
        manager = manager_for(tmp_path / "oauth.json", openai)
        async with openai.client() as client:
            started = await manager.start(client)
        params = query_of(started)
        openai.script(TOKEN_ENDPOINT, (200, grant("access-1", "r", token(params["nonce"]))))
        with pytest.raises(OAuthError) as error:
            await manager.complete({"state": params["state"], "code": "c", "client_id": CLIENT})
        assert error.value.code == "invalid_identity"
        status = await manager.status()
        assert status["connected"] is False and status["accounts"] == []
        flow_id = started["flow_id"]
        assert isinstance(flow_id, str)
        assert (await manager.status(flow_id))["phase"] == "error"

    run(work)


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ({"state": "wrong"}, "invalid_state"),
        ({"error": "access_denied"}, "denied"),
        ({"client_id": "dynamic_agent_client", "code": "c"}, "invalid_client"),
        ({"scope_grant": "missing"}, "missing_scope"),
    ],
)
def test_callback_state_denial_client_and_scope(
    tmp_path: Path, query: dict[str, str], code: str
) -> None:
    openai = FakeOpenAI()

    async def work() -> None:
        manager = manager_for(tmp_path / "oauth.json", openai)
        async with openai.client() as client:
            params = query_of(await manager.start(client))
        openai.script(
            TOKEN_ENDPOINT,
            (200, grant("a", "r", id_token(params["nonce"]), scope="openid offline_access")),
        )
        submitted = {"state": params["state"], "code": "c", "client_id": CLIENT}
        submitted.update(query)
        submitted.pop("scope_grant", None)
        with pytest.raises(OAuthError) as error:
            await manager.complete(submitted)
        assert error.value.code == code
        assert (await manager.status())["connected"] is False
        await manager.close()

    run(work)


@pytest.mark.parametrize(
    "head",
    [
        b"POST /auth/callback?state=s HTTP/1.1\r\nHost: 127.0.0.1:5\r\n\r\n",
        b"GET /other?state=s HTTP/1.1\r\nHost: 127.0.0.1:5\r\n\r\n",
        b"GET /auth/callback?state=s&state=t HTTP/1.1\r\nHost: 127.0.0.1:5\r\n\r\n",
        b"GET http://127.0.0.1:5/auth/callback?state=s HTTP/1.1\r\nHost: 127.0.0.1:5\r\n\r\n",
        b"GET /auth/callback?state=s HTTP/1.1\r\nHost: evil.example\r\n\r\n",
        b"GET /auth/callback?state=s HTTP/1.0\r\nHost: 127.0.0.1:5\r\n\r\n",
    ],
)
def test_loopback_callback_parsing_is_strict(head: bytes) -> None:
    with pytest.raises(ValueError):
        callback.parse(head, netloc="127.0.0.1:5")


def test_loopback_callback_parsing_accepts_the_issued_shape() -> None:
    head = b"GET /auth/callback?state=s&code=c&client_id=x HTTP/1.1\r\nHost: 127.0.0.1:5\r\n\r\n"
    assert callback.parse(head, netloc="127.0.0.1:5") == {
        "state": "s",
        "code": "c",
        "client_id": "x",
    }


def test_one_time_callback_cancel_expiry_and_shutdown(tmp_path: Path) -> None:
    openai = FakeOpenAI()

    async def work() -> None:
        manager = manager_for(tmp_path / "oauth.json", openai, flow_lifetime=0.05)
        async with openai.client() as client:
            started = await manager.start(client)
            flow_id = started["flow_id"]
            assert isinstance(flow_id, str)
            with pytest.raises(OAuthError) as active:
                await manager.start(client)
            assert active.value.code == "flow_active"
            await asyncio.sleep(0.2)
            assert (await manager.status(flow_id))["phase"] == "expired"
            params = query_of(started)
            with pytest.raises(OAuthError) as expired:
                await manager.complete({"state": params["state"], "code": "c"})
            assert expired.value.code == "invalid_state"

            started = await manager.start(client)
            flow_id = started["flow_id"]
            assert isinstance(flow_id, str)
            await manager.cancel(flow_id)
            assert (await manager.status(flow_id))["phase"] == "cancelled"
            with pytest.raises(OAuthError) as unknown:
                await manager.cancel("f" * 43)
            assert unknown.value.status == 404
            await manager.close()
            with pytest.raises(OAuthError) as closed:
                await manager.start(client)
            assert closed.value.code == "closed"

    run(work)


def test_rotation_is_single_flight_durable_and_verified(tmp_path: Path) -> None:
    path = tmp_path / "oauth.json"
    openai = FakeOpenAI()
    on_disk: list[JsonValue] = []

    async def work() -> None:
        clock = [1_000.0]
        manager = manager_for(path, openai)
        manager.clock = lambda: clock[0]
        await login(manager, openai)
        openai.script(TOKEN_ENDPOINT, (200, grant("access-2", "refresh-2", id_token(None))))

        def observe(seen: Seen) -> None:
            if seen.url == TOKEN_ENDPOINT:
                stored = json.loads(path.read_text())
                on_disk.extend(record["tokens"] for record in stored["registrations"].values())

        openai.on_request = observe
        async with openai.client() as client:
            rotated = await asyncio.gather(*(manager.access(client, "access-1") for _ in range(3)))
        assert {item.access_token for item in rotated} == {"access-2"}
        refreshes = [
            seen
            for seen in openai.posts(TOKEN_ENDPOINT)
            if seen.form.get("grant_type") == "refresh_token"
        ]
        assert len(refreshes) == 1
        assert refreshes[0].form == {
            "grant_type": "refresh_token",
            "client_id": CLIENT,
            "refresh_token": "refresh-1",
            "resource": "https://api.openai.com/v1",
        }
        assert on_disk[-1] is None  # retired before the exchange left the process

    run(work)


@pytest.mark.parametrize("failure", ["status", "identity", "scope"])
def test_ambiguous_rotation_fails_closed_without_retry(tmp_path: Path, failure: str) -> None:
    path = tmp_path / "oauth.json"
    openai = FakeOpenAI()

    async def work() -> None:
        manager = manager_for(path, openai)
        await login(manager, openai)
        server_error: JsonValue = {"error": "server_error", "detail": "LEAK-7"}
        replies: dict[str, tuple[int, JsonValue]] = {
            "status": (500, server_error),
            "identity": (200, grant("a2", "r2", id_token(None, subject="intruder"))),
            "scope": (200, grant("a2", "r2", id_token(None), scope="openid")),
        }
        openai.script(TOKEN_ENDPOINT, replies[failure])
        async with openai.client() as client:
            with pytest.raises(OAuthError) as error:
                await manager.access(client, "access-1")
            assert error.value.code == "reconnect_required"
            assert "LEAK-7" not in str(error.value)
            with pytest.raises(OAuthError) as again:
                await manager.access(client)
            assert again.value.code == "login_required"
        refreshes = [
            seen
            for seen in openai.posts(TOKEN_ENDPOINT)
            if seen.form.get("grant_type") == "refresh_token"
        ]
        assert len(refreshes) == 1
        assert (await manager_for(path, openai).status())["connected"] is False

    run(work)


def test_catalog_lists_visible_models_and_reports_rejection(tmp_path: Path) -> None:
    openai = FakeOpenAI()

    async def work() -> None:
        manager = manager_for(tmp_path / "oauth.json", openai)
        await login(manager, openai)
        async with openai.client() as client:
            models = await manager.authorized_models(client)
            assert [model.public() for model in models] == [
                {"id": "gpt-5.1-codex", "name": "GPT-5.1 Codex"}
            ]
            assert openai.gets(CATALOG_ENDPOINT)[0].authorization == "Bearer access-1"
            stale = await manager.access(client)
            openai.script(CATALOG_ENDPOINT, (401, {}))
            with pytest.raises(CatalogRejectedError) as rejected:
                await manager.authorized_models(client, grant=stale)
            assert rejected.value.grant is stale
        # No hidden rotation behind a catalog rejection.
        assert all(seen.form.get("grant_type") != "refresh_token" for seen in openai.seen)

    run(work)


@pytest.mark.parametrize(
    "document",
    [
        {**discovery(), "token_endpoint": "https://evil.example/token"},
        {**discovery(), "jwks_uri": "https://evil.example/jwks"},
        discovery(revocation="https://evil.example/api/accounts/revoke"),
    ],
)
def test_untrusted_discovery_is_refused(tmp_path: Path, document: dict[str, JsonValue]) -> None:
    openai = FakeOpenAI()
    openai.script(DISCOVERY, (200, document))

    async def work() -> None:
        manager = manager_for(tmp_path / "oauth.json", openai)
        async with openai.client() as client:
            with pytest.raises(OAuthError) as error:
                await manager.start(client)
        assert error.value.code == "untrusted_endpoint"
        assert openai.gets(JWKS_ENDPOINT) == []

    run(work)


def test_invalid_or_unsafe_storage_still_allows_reconnect(tmp_path: Path) -> None:
    broken = tmp_path / "broken" / "oauth.json"
    broken.parent.mkdir()
    broken.parent.chmod(0o700)
    broken.write_text('{"schema_version": 1}')
    broken.chmod(0o600)
    unsafe = tmp_path / "unsafe" / "oauth.json"
    unsafe.parent.mkdir()
    unsafe.parent.chmod(0o755)
    unsafe.write_text("{}")
    unsafe.chmod(0o600)

    async def work() -> None:
        for path in (broken, unsafe):
            status = await manager_for(path, FakeOpenAI()).status()
            assert status["connected"] is False
            assert status["error"] == "Stored ChatGPT credentials are invalid; reconnect."

    run(work)


def test_redirects_are_refused(tmp_path: Path) -> None:
    openai = FakeOpenAI()
    openai.script(DISCOVERY, (302, {}))

    async def work() -> None:
        async with openai.client() as client:
            with pytest.raises(OAuthError) as error:
                await manager_for(tmp_path / "oauth.json", openai).start(client)
        assert error.value.code == "untrusted_endpoint"

    run(work)
