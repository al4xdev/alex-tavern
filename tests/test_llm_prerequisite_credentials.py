"""Prerequisite credentials share the generation call's single recovery budget."""

import json

import httpx
import pytest

from src.llm.adapters import (
    provider_adapters,
    register_provider_adapter,
    restore_provider_adapters,
)
from src.llm.adapters.base import CredentialRejectedError
from src.llm.client import AuthenticationError
from src.llm.debug_log import read_entries
from tests.test_llm_credentials import ArtificialResponses, call


class RejectPrerequisite(ArtificialResponses):
    async def resolve_credentials(self, client, provider_config, *, rejected=None):
        credentials = await super().resolve_credentials(client, provider_config, rejected=rejected)
        if not self.refreshed:
            raise CredentialRejectedError(credentials)
        return credentials


@pytest.mark.parametrize("statuses", [[200], [401], [200, 401]])
async def test_prerequisite_rejection_consumes_logical_budget(statuses, monkeypatch):
    snapshot = provider_adapters()
    adapter = RejectPrerequisite()
    register_provider_adapter(adapter)
    requests = []
    queue = iter(statuses)

    def handler(request):
        requests.append(request)
        status = next(queue)
        # Two generation attempts: malformed JSON first, then 401. Recovery
        # already happened before the first dispatch and must not reopen.
        text = "not JSON" if len(statuses) == 2 and len(requests) == 1 else '{"ok":true}'
        return httpx.Response(status, json={"output_text": text})

    async def sleep(_):
        pass

    monkeypatch.setattr("src.llm.client.asyncio.sleep", sleep)
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            if statuses == [200]:
                assert await call(client, session_id="prerequisite-credentials") == {"ok": True}
            else:
                with pytest.raises(AuthenticationError):
                    await call(client)
        assert len(requests) == len(statuses)
        assert sum(value is not None for value in adapter.resolutions) == 1
        if statuses == [200]:
            records = read_entries("prerequisite-credentials", 10)
            assert records[-2]["error_type"] == "CredentialRejectedError"
            serialized = json.dumps(records)
            for secret in (
                "old-access-value",
                "new-access-value",
                "old-refresh-value",
                "new-refresh-value",
            ):
                assert secret not in serialized
    finally:
        restore_provider_adapters(snapshot)
