"""The SuperGrok OAuth manager against a scripted xAI: consent flow, rotation, diagnostics."""

import asyncio
import json
import stat
from collections.abc import Callable, Coroutine
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.grok_supergrok.contracts import (
    BILLING_ENDPOINT,
    CATALOG_ENDPOINT,
    DEVICE_ENDPOINT,
    DISCOVERY,
    TOKEN_ENDPOINT,
    CatalogRejectedError,
    OAuthError,
    Tokens,
)
from backend_logic.extensions.grok_supergrok.oauth import store
from backend_logic.extensions.grok_supergrok.oauth.manager import OAuthManager
from xai_fakes import FakeXai, Seen, grant

from backend_logic.storage.files import JsonValue

DEVICE: dict[str, JsonValue] = {
    "device_code": "device-secret",
    "user_code": "ABCD-EFGH",
    "verification_uri": "https://accounts.x.ai/device",
    "expires_in": 600,
    "interval": 1,
}


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def fast_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    original = asyncio.sleep

    async def immediately(delay: float) -> None:
        await original(0)

    monkeypatch.setattr(asyncio, "sleep", immediately)


def manager_for(path: Path, xai: FakeXai, clock: Clock | None = None) -> OAuthManager:
    timer = clock or Clock()
    return OAuthManager(path, client_factory=xai.client, clock=timer, monotonic=timer)


def connected(path: Path, *, access: str = "access-1", refresh_in: float = 3000) -> None:
    now = Clock().now
    store.persist(path, Tokens(access, "refresh-1", now + 3600, now + refresh_in))


async def finished(manager: OAuthManager, flow_id: str) -> dict[str, JsonValue]:
    for _ in range(200):
        status = await manager.flow_status(flow_id)
        if status["phase"] != "pending":
            return status
        await asyncio.sleep(0)
    raise AssertionError("device flow did not finish")


def run[T](work: Callable[[], Coroutine[None, None, T]]) -> T:
    return asyncio.run(work())


@pytest.mark.usefixtures("fast_sleep")
def test_device_login_pending_slow_down_success_restart_and_disconnect(tmp_path: Path) -> None:
    path = tmp_path / "storage" / "oauth.json"
    xai = FakeXai()
    xai.script(DEVICE_ENDPOINT, (200, DEVICE))
    xai.script(
        TOKEN_ENDPOINT,
        (400, {"error": "authorization_pending"}),
        (400, {"error": "slow_down"}),
        (200, grant("access-1")),
    )

    async def work() -> None:
        manager = manager_for(path, xai)
        started = await manager.start()
        assert started["phase"] == "pending"
        assert started["user_code"] == "ABCD-EFGH"
        assert started["verification_uri"] == "https://accounts.x.ai/device"
        assert "device-secret" not in json.dumps(started)
        flow_id = started["flow_id"]
        assert isinstance(flow_id, str)
        result = await finished(manager, flow_id)
        # The capability values are cleared once the flow ends.
        assert result["phase"] == "connected"
        assert result["user_code"] == "" and result["verification_uri"] == ""
        status = await manager.connection_status()
        assert status["connected"] is True and status["subscription_verified"] is False

        # The device grant form is exact; the public client never sends a secret.
        polls = xai.posts(TOKEN_ENDPOINT)
        assert len(polls) == 3
        assert polls[0].form == {
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": "b1a00492-073a-47ea-816f-4c329264a828",
            "device_code": "device-secret",
        }
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700

        restarted = manager_for(path, xai)
        assert (await restarted.connection_status())["connected"] is True
        await restarted.disconnect()
        assert json.loads(path.read_text()) is None
        assert (await restarted.connection_status())["connected"] is False

    run(work)


@pytest.mark.usefixtures("fast_sleep")
@pytest.mark.parametrize(
    ("error", "phase"),
    [("access_denied", "denied"), ("expired_token", "expired"), ("server_error", "error")],
)
def test_device_terminal_errors_do_not_echo_the_provider_body(
    tmp_path: Path, error: str, phase: str
) -> None:
    xai = FakeXai()
    xai.script(DEVICE_ENDPOINT, (200, DEVICE))
    xai.script(TOKEN_ENDPOINT, (400, {"error": error, "error_description": "LEAK-123"}))

    async def work() -> None:
        manager = manager_for(tmp_path / "oauth.json", xai)
        flow_id = (await manager.start())["flow_id"]
        assert isinstance(flow_id, str)
        result = await finished(manager, flow_id)
        assert result["phase"] == phase
        assert "LEAK-123" not in json.dumps(result)
        assert not (tmp_path / "oauth.json").exists()

    run(work)


def test_flow_nonce_cancel_rate_limit_and_shutdown(tmp_path: Path) -> None:
    xai = FakeXai()
    xai.script(DEVICE_ENDPOINT, (200, DEVICE))
    xai.script(TOKEN_ENDPOINT, (400, {"error": "authorization_pending"}))
    clock = Clock()

    async def work() -> None:
        manager = manager_for(tmp_path / "oauth.json", xai, clock)
        flow_id = (await manager.start())["flow_id"]
        assert isinstance(flow_id, str)
        with pytest.raises(OAuthError) as active:
            await manager.start()
        assert active.value.code == "flow_active"
        with pytest.raises(OAuthError) as unknown:
            await manager.flow_status("x" * 43)
        assert unknown.value.status == 404
        await manager.cancel(flow_id)
        assert (await manager.flow_status(flow_id))["phase"] == "cancelled"
        with pytest.raises(OAuthError) as limited:
            await manager.start()
        assert limited.value.code == "rate_limited"
        clock.now += 11
        flow_id = (await manager.start())["flow_id"]
        assert isinstance(flow_id, str)
        await manager.close()
        assert (await manager.flow_status(flow_id))["phase"] == "cancelled"
        with pytest.raises(OAuthError) as closed:
            await manager.start()
        assert closed.value.code == "closed"

    run(work)


@pytest.mark.parametrize(
    "field", ["issuer", "token_endpoint", "device_authorization_endpoint", "grant_types_supported"]
)
def test_discovery_must_match_the_trusted_protocol(tmp_path: Path, field: str) -> None:
    xai = FakeXai()
    document: dict[str, JsonValue] = {
        "issuer": "https://auth.x.ai",
        "token_endpoint": TOKEN_ENDPOINT,
        "device_authorization_endpoint": DEVICE_ENDPOINT,
        "grant_types_supported": ["urn:ietf:params:oauth:grant-type:device_code"],
    }
    document[field] = "https://evil.example/token" if field != "grant_types_supported" else []
    xai.script(DISCOVERY, (200, document))

    async def work() -> None:
        with pytest.raises(OAuthError) as error:
            await manager_for(tmp_path / "oauth.json", xai).start()
        assert error.value.code == "untrusted_endpoint"
        assert xai.posts(DEVICE_ENDPOINT) == []

    run(work)


@pytest.mark.parametrize(
    "uri", ["http://accounts.x.ai/device", "https://evil.example/device", "https://u:p@x.ai/"]
)
def test_untrusted_verification_url_is_refused(tmp_path: Path, uri: str) -> None:
    xai = FakeXai()
    xai.script(DEVICE_ENDPOINT, (200, {**DEVICE, "verification_uri": uri}))

    async def work() -> None:
        with pytest.raises(OAuthError) as error:
            await manager_for(tmp_path / "oauth.json", xai).start()
        assert error.value.code == "untrusted_endpoint"

    run(work)


def test_redirects_are_refused(tmp_path: Path) -> None:
    xai = FakeXai()
    xai.script(DISCOVERY, (302, {"location": "https://evil.example"}))

    async def work() -> None:
        with pytest.raises(OAuthError) as error:
            await manager_for(tmp_path / "oauth.json", xai).start()
        assert error.value.code == "untrusted_endpoint"

    run(work)


def test_single_flight_rotation_retires_the_grant_before_sending_it(tmp_path: Path) -> None:
    path = tmp_path / "oauth.json"
    connected(path)
    xai = FakeXai()
    xai.script(TOKEN_ENDPOINT, (200, grant("access-2", "refresh-2")))
    on_disk: list[JsonValue] = []

    def observe(seen: Seen) -> None:
        if seen.url == TOKEN_ENDPOINT:
            on_disk.append(json.loads(path.read_text()))

    xai.on_request = observe

    async def work() -> None:
        manager = manager_for(path, xai)
        async with xai.client() as client:
            rotated = await asyncio.gather(*(manager.access(client, "access-1") for _ in range(3)))
        # One exchange for the whole generation; later callers see the new grant.
        assert len(xai.posts(TOKEN_ENDPOINT)) == 1
        assert xai.posts(TOKEN_ENDPOINT)[0].form["refresh_token"] == "refresh-1"
        assert {tokens.access for tokens in rotated} == {"access-2"}
        assert on_disk == [None]
        assert json.loads(path.read_text())["refresh_token"] == "refresh-2"

    run(work)


@pytest.mark.parametrize("status", [400, 500])
def test_ambiguous_refresh_clears_the_grant_without_retry(tmp_path: Path, status: int) -> None:
    path = tmp_path / "oauth.json"
    connected(path, refresh_in=-1)
    xai = FakeXai()
    xai.script(TOKEN_ENDPOINT, (status, {"error": "invalid_grant", "detail": "LEAK-9"}))

    async def work() -> None:
        manager = manager_for(path, xai)
        async with xai.client() as client:
            with pytest.raises(OAuthError) as error:
                await manager.access(client)
        assert error.value.code == "reconnect_required"
        assert "LEAK-9" not in str(error.value)
        assert len(xai.posts(TOKEN_ENDPOINT)) == 1
        assert json.loads(path.read_text()) is None
        assert (await manager.connection_status())["connected"] is False

    run(work)


def test_cancelled_refresh_retires_the_grant(tmp_path: Path) -> None:
    path = tmp_path / "oauth.json"
    connected(path, refresh_in=-1)
    xai = FakeXai()

    async def work() -> None:
        entered = asyncio.Event()

        async def hanging(request: httpx.Request) -> httpx.Response:
            if str(request.url) == TOKEN_ENDPOINT:
                entered.set()
                await asyncio.Event().wait()
            return xai.handle(request)

        manager = manager_for(path, xai)
        async with httpx.AsyncClient(transport=httpx.MockTransport(hanging)) as client:
            task = asyncio.create_task(manager.access(client))
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        # The server may have consumed the rotating grant: reconnect, never resurrect it.
        assert (await manager.connection_status())["connected"] is False
        assert json.loads(path.read_text()) is None

    run(work)


def test_catalog_filters_rows_caches_and_never_recovers_for_inference(tmp_path: Path) -> None:
    path = tmp_path / "oauth.json"
    connected(path)
    xai = FakeXai()

    async def work() -> None:
        manager = manager_for(path, xai)
        async with xai.client() as client:
            tokens, models = await manager.authorized_models(client, recover=False)
            again = await manager.authorized_models(client, recover=False)
        assert tokens.access == "access-1"
        assert [model.public() for model in models] == [
            {
                "id": "grok-4.20-0309-non-reasoning",
                "name": "grok-4.20-0309-non-reasoning",
                "context_window": 131072,
            }
        ]
        assert again[1] == models
        assert len(xai.gets(CATALOG_ENDPOINT)) == 1
        assert xai.gets(CATALOG_ENDPOINT)[0].authorization == "Bearer access-1"
        assert "access-1" not in repr(tokens)

        rejecting = FakeXai()
        rejecting.script(CATALOG_ENDPOINT, (401, {"error": "unauthorized"}))
        fresh = manager_for(path, rejecting)
        async with rejecting.client() as client:
            with pytest.raises(CatalogRejectedError) as rejected:
                await fresh.authorized_models(client, recover=False)
        assert rejected.value.tokens.access == "access-1"
        assert rejecting.posts(TOKEN_ENDPOINT) == []

    run(work)


def test_owner_catalog_recovers_once_after_a_401(tmp_path: Path) -> None:
    path = tmp_path / "oauth.json"
    connected(path)
    xai = FakeXai()
    xai.script(CATALOG_ENDPOINT, (401, {}), (200, {"data": [{"id": "grok-x"}]}))
    xai.script(TOKEN_ENDPOINT, (200, grant("access-2", "refresh-2")))

    async def work() -> None:
        manager = manager_for(path, xai)
        async with xai.client() as client:
            tokens, models = await manager.authorized_models(client)
        assert tokens.access == "access-2"
        assert [model.id for model in models] == ["grok-x"]
        assert len(xai.posts(TOKEN_ENDPOINT)) == 1

    run(work)


def test_catalog_check_and_billing_use_only_a_current_token(tmp_path: Path) -> None:
    path = tmp_path / "oauth.json"
    connected(path, refresh_in=-1)
    xai = FakeXai()
    xai.script(
        BILLING_ENDPOINT,
        (
            200,
            {
                "config": {
                    "isUnifiedBillingUser": True,
                    "onDemandCap": {"val": 10},
                    "onDemandUsed": {"val": "3"},
                    "prepaidBalance": {"val": -1},
                    "paymentMethod": {"val": "visa-1234"},
                }
            },
        ),
    )
    clock = Clock()

    async def work() -> None:
        manager = manager_for(path, xai, clock)
        async with xai.client() as client:
            # Inside the early refresh window: still no rotation for these reads.
            _, models = await manager.authorized_models(client, recover=False, refresh=False)
            counters = await manager.billing(client)
            assert counters == {"isUnifiedBillingUser": True, "onDemandCap": 10}
            assert xai.posts(TOKEN_ENDPOINT) == []
            assert [model.id for model in models] == ["grok-4.20-0309-non-reasoning"]
            clock.now += 7200
            for read in (manager.billing(client), manager.authorized_models(client, refresh=False)):
                with pytest.raises(OAuthError) as expired:
                    await read
                assert expired.value.code == "authorization_required"
        assert xai.posts(TOKEN_ENDPOINT) == []

    run(work)


def test_invalid_stored_credentials_still_allow_the_reconnect_ui(tmp_path: Path) -> None:
    path = tmp_path / "oauth.json"
    path.write_text('{"schema_version": 1, "access_token": 7}')
    path.chmod(0o600)
    insecure = tmp_path / "insecure.json"
    connected(insecure)
    insecure.chmod(0o644)

    async def work() -> None:
        for broken in (path, insecure):
            status = await manager_for(broken, FakeXai()).connection_status()
            assert status["connected"] is False
            assert status["error"] == "Stored SuperGrok credentials are invalid; reconnect."

    run(work)


def test_cancel_after_an_unobserved_completion_clears_that_grant(
    tmp_path: Path, fast_sleep: None
) -> None:
    path = tmp_path / "oauth.json"
    xai = FakeXai()
    xai.script(DEVICE_ENDPOINT, (200, DEVICE))
    xai.script(TOKEN_ENDPOINT, (200, grant("access-1")))

    async def work() -> None:
        manager = manager_for(path, xai)
        flow_id = (await manager.start())["flow_id"]
        assert isinstance(flow_id, str)
        for _ in range(50):
            if (await manager.connection_status())["connected"]:
                break
            await asyncio.sleep(0)
        await manager.cancel(flow_id)
        assert json.loads(path.read_text()) is None

    run(work)
