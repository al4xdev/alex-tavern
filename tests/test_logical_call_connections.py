"""Coordinator rehearsal of the actual logical owner and accepted child families."""

import json
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Literal

import httpx
import pytest
from provider_binding_fakes import ProviderFake
from test_application_settings_connections import prepare as application
from test_config_active_connections import Extension
from test_config_decode_connections import make_spec
from test_llm_exchange_connections import Adapter, Bytes

from backend_logic.llm.call import run as calling
from backend_logic.llm.call.contracts import CallError, EvidenceError, Fresh, Input, Observation
from backend_logic.llm.call.pipeline import Pipe as CallPipe
from backend_logic.llm.credentials.contracts import CredentialRejectedError, Credentials
from backend_logic.llm.estimate.contracts import CharacterCount, EstimatedTokens, PromptEstimate
from backend_logic.llm.evidence.contracts import (
    ObservationEvidence,
    Record,
    RequestEvidence,
    ResponseEvidence,
    SanitizedRecord,
)
from backend_logic.llm.evidence.prepare.pipeline import Pipe as EvidencePipe
from backend_logic.llm.exchange.contracts import StatusFailure
from backend_logic.llm.request.contracts import JsonObject, Message
from backend_logic.llm.response.extract.contracts import ExtractedResponse, ProviderContent
from backend_logic.llm.response.parse.contracts import ContentError
from backend_logic.llm.target.contracts import ApiBase, ModelName, TargetConfiguration
from backend_logic.llm.target.contracts import Input as TargetInput
from backend_logic.llm.transport.envelope.contracts import JsonEnvelope
from backend_logic.llm.transport.envelope.contracts import Output as Envelope
from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.active.request.contracts import RequestDefaults
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderRecord,
    Secret,
    SecretName,
    TokenCount,
)
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue


def initial() -> Input:
    spec = make_spec(ProviderId("fixture"), cloud=True, number=3, events=[])
    defaults = RequestDefaults(
        ActiveConfiguration(
            application("configured").expected,
            ProviderRecord(
                spec.name,
                deepcopy(spec.common),
                {SecretName("api_key"): Secret("config-secret")},
                Extension(True, "extension", [3]),
            ),
        )
    )
    return Input(
        TargetInput(defaults, ModelName("model"), ApiBase("https://fixture.invalid"), False),
        Fresh((Message("user", "visible material"),), JsonObject(), TokenCount(16), "Portuguese"),
        Observation(
            SessionId("session-private"), 4, "director", "hint_omitted", "operation-private"
        ),
        2,
    )


class Policy:
    name = ProviderId("fixture")

    def validate_endpoint(self, api_base: str) -> None:
        assert api_base == "https://fixture.invalid"


@dataclass
class Resolver:
    actions: tuple[Literal["grant", "reject"], ...]
    name: ProviderId = ProviderId("fixture")
    rejected: list[Credentials | None] = field(default_factory=list)

    async def resolve(
        self,
        config: TargetConfiguration,
        *,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Credentials:
        assert config.target.model == config.settings.model == "model"
        assert config.target.api_base == "https://fixture.invalid" and not client.is_closed
        self.rejected.append(rejected)
        index = len(self.rejected)
        material = Credentials(
            {"Authorization": f"Bearer grant-{index}"}, (f"grant-{index}",), True
        )
        if self.actions[index - 1] == "reject":
            raise CredentialRejectedError(material)
        return material


@dataclass
class Extractor:
    contents: tuple[str, ...]
    name: ProviderId = ProviderId("fixture")
    calls: int = 0

    def extract(self, envelope: Envelope) -> ExtractedResponse:
        raw = self.contents[self.calls]
        self.calls += 1
        assert envelope == JsonEnvelope(
            {"choices": [{"message": {"content": raw}}], "debug_token": "grant-1"}
        )
        return ExtractedResponse(ProviderContent(raw), None, None, None)


@dataclass
class Sink:
    failure: Literal["none", "pre_credentials", "pre_dispatch", "post_dispatch"] = "none"
    events: list[SanitizedRecord] = field(default_factory=list)

    async def append(self, session_id: SessionId, record: SanitizedRecord) -> None:
        assert session_id == "session-private"
        assert record.observation.guard_retry == "hint_omitted"
        assert record.request.model == record.request.body["model"] == "model"
        if record.response is not None and record.response.body is not None:
            assert "grant-1" not in record.response.body
        self.events.append(deepcopy(record))
        if record.phase == self.failure:
            raise KeyError("fixture observer failure must not regenerate")


def finite_leaves(monkeypatch: pytest.MonkeyPatch) -> None:
    def credentials(pipe: CallPipe, material: Credentials) -> CallPipe:
        assert material.sensitive_values in (("grant-1",), ("grant-2",), ("grant-3",))
        pipe.container.credentials = Credentials(
            dict(material.headers), material.sensitive_values, material.refreshable
        )
        pipe.container.sensitive_values.update(material.sensitive_values)
        return pipe

    def retryable(pipe: CallPipe) -> bool:
        last = pipe.container.last
        assert last is not None and not last.close_failed
        if isinstance(last.failure, StatusFailure):
            assert last.failure.status in (401, 403)
            return False
        assert isinstance(last.failure, ContentError) and last.failure.code == "json"
        return True

    def project(pipe: EvidencePipe) -> EvidencePipe:
        item = pipe.container.input
        assert item is not None and item.request.target.model == "model"
        assert item.request.effective_messages[-1] == Message("user", "visible material")
        # Authored policy text, not a count captured from production as its own oracle.
        expected_system = (
            "- Always respond and write in Portuguese.\n"
            "- Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere in your writing; "
            "use commas, periods, or parentheses instead."
        )
        assert item.request.effective_messages == (
            Message("system", expected_system),
            Message("user", "visible material"),
        )
        characters = len(expected_system) + len("visible material")
        assert item.input_estimate == PromptEstimate(
            CharacterCount(characters), EstimatedTokens(characters // 4)
        )
        assert "config-secret" in item.sensitive_values
        observation = item.observation
        response: ResponseEvidence | None = None
        if item.recovery is not None:
            recovery = item.recovery
            response = ResponseEvidence(
                recovery.dispatched,
                recovery.status,
                recovery.captured.body.decode() if recovery.captured is not None else None,
                "none" if recovery.captured is not None else "not_captured",
                recovery.extracted.content if recovery.extracted is not None else None,
                recovery.admitted is not None,
                recovery.elapsed_seconds,
                recovery.closed,
                recovery.close_failed,
                None,
                recovery.received_bytes,
                None,
                None,
                None,
                None,
            )
        assert isinstance(item.response, JsonObject)
        pipe.container.record = Record(
            ObservationEvidence(
                observation.session_id,
                observation.turn_number,
                observation.agent,
                observation.attempt,
                observation.guard_retry,
                observation.operation_id,
            ),
            item.phase,
            item.scope,
            item.submitted_messages,
            RequestEvidence(
                "fixture",
                "model",
                "https://fixture.invalid",
                False,
                "https://fixture.invalid/generate",
                "absolute",
                item.request.effective_messages,
                deepcopy(item.request.body),
                TokenCount(16),
                "json",
                item.response,
            ),
            item.input_estimate,
            response,
        )
        return pipe

    def sanitize(pipe: EvidencePipe) -> EvidencePipe:
        record = pipe.container.record
        assert record is not None
        # Finite fixture policy only: the actual response contains this known secret.
        if record.response is not None and record.response.body is not None:
            record = replace(
                record,
                response=replace(
                    record.response, body=record.response.body.replace("grant-1", "[REDACTED]")
                ),
            )
        pipe.container.sanitized = SanitizedRecord(record)
        return pipe

    monkeypatch.setattr(CallPipe, "remember_credentials", credentials)
    monkeypatch.setattr(CallPipe, "generation_retryable", retryable)
    monkeypatch.setattr(EvidencePipe, "project", project)
    monkeypatch.setattr(EvidencePipe, "sanitize", sanitize)


type Case = Literal[
    "success",
    "json_retry",
    "refresh",
    "prerequisite",
    "shared_exhausted",
    "pre_credentials",
    "pre_dispatch",
    "post_dispatch",
    "forbidden",
]


@pytest.mark.parametrize("finite", [True, False])
@pytest.mark.parametrize(
    "case",
    [
        "success",
        "json_retry",
        "refresh",
        "prerequisite",
        "shared_exhausted",
        "pre_credentials",
        "pre_dispatch",
        "post_dispatch",
        "forbidden",
    ],
)
async def test_real_logical_owner_orders_auth_effects_evidence_and_retries(
    monkeypatch: pytest.MonkeyPatch, finite: bool, case: Case
) -> None:
    if finite:
        finite_leaves(monkeypatch)
    source = initial()
    before = deepcopy(source)
    responses: tuple[tuple[int, str], ...]
    actions: tuple[Literal["grant", "reject"], ...]
    if case == "json_retry":
        responses, actions = ((200, "invalid"), (200, '{"speech":"ok"}')), ("grant", "grant")
    elif case == "refresh":
        responses, actions = ((401, "denied"), (200, '{"speech":"ok"}')), ("grant", "grant")
    elif case == "prerequisite":
        responses, actions = ((200, '{"speech":"ok"}'),), ("reject", "grant")
    elif case == "shared_exhausted":
        responses, actions = ((200, "invalid"), (401, "denied")), ("reject", "grant", "grant")
    elif case == "forbidden":
        responses, actions = ((403, "denied"),), ("grant",)
    else:
        responses, actions = ((200, '{"speech":"ok"}'),), ("grant",)
    resolver = Resolver(actions)
    extractor = Extractor(tuple(raw for status, raw in responses if status == 200))
    sink = Sink(case if case in ("pre_credentials", "pre_dispatch", "post_dispatch") else "none")
    provider = ProviderFake(Policy(), Adapter(), resolver, extractor)
    requests: list[httpx.Request] = []
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def handle(request: httpx.Request) -> httpx.Response:
        status, raw = responses[len(requests)]
        requests.append(request)
        assert b'"model":"model"' in request.content
        assert sink.events[-1].request.output_tokens == 16
        first = sink.events[-1].request.effective_messages[0]
        assert isinstance(first, Message)
        assert first.role == "system"
        assert b"hint_omitted" not in request.content and b"session-private" not in request.content
        assert sink.events[-1].phase == "pre_dispatch"
        body: JsonValue = {"choices": [{"message": {"content": raw}}], "debug_token": "grant-1"}
        return httpx.Response(status, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        if case in ("pre_credentials", "pre_dispatch", "post_dispatch"):
            with pytest.raises(EvidenceError) as failed:
                await calling.run(
                    source,
                    registry=Registry((provider,)),
                    client=client,
                    sink=sink,
                    sleep=sleep,
                )
            recovery = failed.value.recovery
            assert (recovery.result is not None) == (case == "post_dispatch")
            assert recovery.pending_evidence_phase == case
            assert len(requests) == (1 if case == "post_dispatch" else 0)
        elif case in ("shared_exhausted", "forbidden"):
            with pytest.raises(CallError) as failed_call:
                await calling.run(
                    source,
                    registry=Registry((provider,)),
                    client=client,
                    sink=sink,
                    sleep=sleep,
                )
            recovery = failed_call.value.recovery
            assert recovery.result is None
        else:
            result = await calling.run(
                source,
                registry=Registry((provider,)),
                client=client,
                sink=sink,
                sleep=sleep,
            )
            recovery = result.recovery
            assert result.exchange.extracted.content == '{"speech":"ok"}'
        assert not client.is_closed
    assert source == before and provider.preparations == 1
    assert sleeps == ([0.5] if case in ("json_retry", "shared_exhausted") else [])
    assert recovery.refresh_used == (case in ("refresh", "prerequisite", "shared_exhausted"))
    assert recovery.attempt_count == (
        3
        if case == "shared_exhausted"
        else 2
        if case in ("json_retry", "refresh", "prerequisite")
        else 1
    )
    assert len(resolver.rejected) == (0 if case == "pre_credentials" else recovery.attempt_count)
    if case in ("refresh", "prerequisite", "shared_exhausted"):
        assert resolver.rejected[1] is not None and resolver.rejected[1].sensitive_values == (
            "grant-1",
        )
    assert [item.attempt for item in recovery.authorizations] == list(
        range(1, len(resolver.rejected) + 1)
    )
