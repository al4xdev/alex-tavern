"""Credential ownership and retry policy; real authorization/exchange segments, no providers."""

from collections.abc import Iterator, Mapping
from dataclasses import replace
from typing import Literal

import httpx
import pytest
from provider_binding_fakes import ProviderFake
from test_llm_exchange_connections import Adapter, Bytes
from test_logical_call_connections import Extractor, Policy, Resolver, initial

from backend_logic.llm.call.pipeline import Pipe
from backend_logic.llm.credentials.contracts import Credentials
from backend_logic.llm.exchange.contracts import (
    Failure,
    InternalFailure,
    NativeTimeoutFailure,
    Observation,
    Output,
    Phase,
    Recovery,
    StatusFailure,
    TransportFailure,
)
from backend_logic.llm.response.extract.contracts import ErrorCode as ExtractionCode
from backend_logic.llm.response.extract.contracts import (
    ExtractedResponse,
    ExtractionError,
    ExtractionResultError,
    ProviderContent,
)
from backend_logic.llm.response.extract.contracts import Input as ExtractionInput
from backend_logic.llm.response.parse.contracts import ContentError, TextOutput
from backend_logic.llm.structured.admit.contracts import (
    AdmissionResultError,
    DecodedJson,
    RootShapeError,
)
from backend_logic.llm.structured.admit.contracts import Input as AdmissionInput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.llm.structured.value.contracts import ErrorCode as ValueCode
from backend_logic.llm.structured.value.contracts import Input as ValueInput
from backend_logic.llm.structured.value.contracts import ValueResultError, ValueValidationError
from backend_logic.llm.transport.contracts import (
    ByteCount,
    CapturedResponse,
    CaptureLimitError,
    CaptureResultError,
    DecodedBytes,
    StatusCode,
)
from backend_logic.llm.transport.envelope.contracts import (
    EnvelopeError,
    EnvelopeResultError,
    JsonEnvelope,
)
from backend_logic.llm.transport.envelope.contracts import ErrorCode as EnvelopeCode
from backend_logic.llm.transport.envelope.contracts import Input as EnvelopeInput
from backend_logic.runtime.config.providers.contracts import ProviderId
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.sessions.state.contracts import SessionId


def captured() -> CapturedResponse:
    return CapturedResponse(StatusCode(200), (), DecodedBytes(b'{"content":"private"}'))


def extracted() -> ExtractedResponse:
    return ExtractedResponse(ProviderContent("private"), None, None, None)


def recovery(failure: Failure | None, phase: Phase) -> Recovery:
    """State at the relevant failed stage, after the owner's cleanup boundary."""
    has_body = phase not in ("prepare", "dispatch", "capture")
    body = captured() if has_body else None
    if isinstance(failure, StatusFailure) and body is not None:
        body = replace(body, status=failure.status)
    return Recovery(
        Observation(SessionId("private-session"), 3, "director", 2, "physical_action", None),
        phase,
        phase != "prepare",
        body.status if body is not None else None,
        ByteCount(len(body.body)) if body is not None else None,
        0.25,
        has_body,
        False,
        body,
        extracted() if phase in ("admit", "materialize") else None,
        None,
        failure,
    )


def assert_policy(failure: Failure | None, phase: Phase, expected: bool) -> None:
    pipe = Pipe()
    pipe.container.last = recovery(failure, phase)
    pipe.container.attempt_count = 2
    pipe.container.refresh_used = True
    pipe.container.scope = "exchange"
    pipe.container.sensitive_values.add("older-secret")
    before = replace(pipe.container)
    assert pipe.generation_retryable() is expected
    assert pipe.generation_retryable() is expected
    assert pipe.container == before
    assert pipe.container.sensitive_values == {"older-secret"}


@pytest.mark.parametrize("kind", ["request", "timeout"])
def test_transport_failure_is_retryable_without_spending_budget(
    kind: Literal["request", "timeout"],
) -> None:
    assert_policy(TransportFailure(kind), "dispatch", True)


@pytest.mark.parametrize(
    "status,expected",
    [
        (199, True),
        (200, False),
        (204, False),
        (299, False),
        (300, True),
        (301, True),
        (302, True),
        (307, True),
        (308, True),
        (399, True),
        (400, False),
        (401, False),
        (403, False),
        (404, False),
        (408, True),
        (418, False),
        (422, False),
        (429, True),
        (499, False),
        (500, True),
        (502, True),
        (503, True),
        (599, True),
    ],
)
def test_status_policy_keeps_source_non_4xx_rule(status: int, expected: bool) -> None:
    assert_policy(StatusFailure(StatusCode(status)), "status", expected)


@pytest.mark.parametrize(
    "code", ["json", "utf8", "stream_size", "invalid_frame", "unterminated", "no_events"]
)
def test_envelope_retry_is_json_only(code: EnvelopeCode) -> None:
    assert_policy(EnvelopeError(code), "envelope", code == "json")


@pytest.mark.parametrize(
    "code", ["provider_mismatch", "invalid_envelope", "json_payload", "missing_key", "internal"]
)
def test_extraction_retry_is_json_or_missing_key_only(code: ExtractionCode) -> None:
    assert_policy(ExtractionError(code), "extract", code in ("json_payload", "missing_key"))


@pytest.mark.parametrize("code", ["json", "nonfinite", "depth"])
def test_content_retry_does_not_include_depth(code: Literal["json", "nonfinite", "depth"]) -> None:
    assert_policy(ContentError(code), "admit", code != "depth")


@pytest.mark.parametrize(
    "code",
    [
        "type",
        "enum",
        "const",
        "string_length",
        "pattern",
        "number_bounds",
        "required",
        "additional_property",
        "array_length",
    ],
)
def test_structured_value_rejections_are_retryable(code: ValueCode) -> None:
    assert_policy(ValueValidationError(code, ()), "admit", True)


def test_wrong_root_is_retryable_and_absent_attempt_is_not() -> None:
    assert_policy(RootShapeError(), "admit", True)
    assert not Pipe().generation_retryable()
    assert_policy(None, "dispatch", False)


type TerminalKind = Literal[
    "native_timeout",
    "internal",
    "capture_limit",
    "capture_result",
    "envelope_result",
    "extraction_result",
    "value_result",
    "admission_result",
]


@pytest.mark.parametrize(
    "kind",
    [
        "native_timeout",
        "internal",
        "capture_limit",
        "capture_result",
        "envelope_result",
        "extraction_result",
        "value_result",
        "admission_result",
    ],
)
def test_every_terminal_failure_family_is_nonretryable(kind: TerminalKind) -> None:
    failure: Failure
    phase: Phase
    schema = decode_schema({"type": "string"})
    if kind == "native_timeout":
        failure, phase = NativeTimeoutFailure("capture"), "capture"
    elif kind == "internal":
        failure, phase = InternalFailure("extract"), "extract"
    elif kind == "capture_limit":
        failure, phase = CaptureLimitError(ByteCount(4 * 1024 * 1024 + 1)), "capture"
    elif kind == "capture_result":
        source = httpx.Response(200, content=b"private")
        failure = CaptureResultError(source, (b"private",), ByteCount(7))
        phase = "capture"
    elif kind == "envelope_result":
        failure = EnvelopeResultError(
            EnvelopeInput(captured(), "json"), JsonEnvelope({"content": "private"}), None
        )
        phase = "envelope"
    elif kind == "extraction_result":
        failure = ExtractionResultError(
            ExtractionInput(ProviderId("fixture"), JsonEnvelope({"content": "private"})),
            extracted(),
        )
        phase = "extract"
    elif kind == "value_result":
        failure, phase = ValueResultError(ValueInput("private", schema)), "admit"
    else:
        failure = AdmissionResultError(
            AdmissionInput(DecodedJson("private"), schema, "any_json"), None
        )
        phase = "admit"
    assert_policy(failure, phase, False)


@pytest.mark.parametrize(
    "failure,phase",
    [
        (TransportFailure("request"), "capture"),
        (StatusFailure(StatusCode(503)), "status"),
        (EnvelopeError("json"), "envelope"),
        (ExtractionError("missing_key"), "extract"),
        (ContentError("json"), "admit"),
        (ValueValidationError("required", ()), "admit"),
        (RootShapeError(), "admit"),
    ],
)
def test_close_failure_overrides_each_retryable_family(failure: Failure, phase: Phase) -> None:
    pipe = Pipe()
    pipe.container.last = replace(recovery(failure, phase), close_failed=True, closed=False)
    assert not pipe.generation_retryable()
    assert pipe.container.last.failure is failure


def test_admitted_success_and_private_materialization_recovery_do_not_regenerate() -> None:
    admitted = TextOutput(ProviderContent("private"))
    receipt = replace(recovery(None, "materialize"), admitted=admitted)
    pipe = Pipe()
    pipe.container.last = receipt
    pipe.container.result = Output(captured(), extracted(), admitted, receipt)
    assert not pipe.generation_retryable()
    # The exchange can fail materialization after admission without returning Output.
    pipe.container.result = None
    pipe.container.last = replace(receipt, failure=InternalFailure("materialize"))
    assert not pipe.generation_retryable()
    assert pipe.container.last.admitted is admitted


def test_classifier_never_formats_an_error_or_follows_its_cause() -> None:
    class UnprintableError(ExtractionError):
        def __str__(self) -> str:
            raise AssertionError("exception text is not policy")

        def __repr__(self) -> str:
            raise AssertionError("exception repr is not policy")

    failure = UnprintableError("invalid_envelope")
    failure.__cause__ = KeyError("not permission to regenerate")
    assert_policy(failure, "extract", False)


def test_credential_snapshots_accumulate_headers_declared_and_config_secrets() -> None:
    pipe = Pipe()
    pipe.container.sensitive_values.add("config-secret")
    headers = {
        "aUtHoRiZaTiOn": "Bearer first-secret",
        "PROXY-AUTHORIZATION": "Basic proxy-secret",
        "Cookie": "session=cookie-secret; other=other-secret",
        "sEt-CoOkIe": "session=response-secret; HttpOnly",
        "X-aPi-kEy": "key-secret",
        "X-Public": "not-a-secret",
        "Empty": "",
    }
    material = Credentials(headers, ("declared-secret", "", "declared-secret"), True)
    assert pipe.remember_credentials(material) is pipe
    owned = pipe.container.credentials
    assert owned is not None and owned is not material and owned.headers is not headers
    assert owned == material
    assert pipe.container.sensitive_values == {
        "config-secret",
        "declared-secret",
        "Bearer first-secret",
        "first-secret",
        "Basic proxy-secret",
        "proxy-secret",
        "session=cookie-secret; other=other-secret",
        "session=response-secret; HttpOnly",
        "cookie-secret",
        "other-secret",
        "response-secret",
        "key-secret",
    }
    headers["aUtHoRiZaTiOn"] = "Bearer caller-mutation"
    assert owned.headers["aUtHoRiZaTiOn"] == "Bearer first-secret"
    assert "caller-mutation" not in pipe.container.sensitive_values
    pipe.next_attempt()
    assert pipe.container.credentials is None
    second = Credentials({"Authorization": "Bearer second-secret"}, ("declared-second",), False)
    pipe.remember_credentials(second)
    assert pipe.container.credentials == second and pipe.container.credentials is not second
    assert {
        "config-secret",
        "first-secret",
        "second-secret",
        "declared-second",
    } <= pipe.container.sensitive_values
    assert owned.headers["aUtHoRiZaTiOn"] == "Bearer first-secret"


@pytest.mark.parametrize(
    "value,suffix",
    [
        ("Bearer token", "token"),
        ("Basic encoded", "encoded"),
        ("Bearer\ttab-token", "tab-token"),
        ("Bearer   spaced-token", "spaced-token"),
        ("Bearer", None),
        ("Bearer ", None),
        ("", None),
    ],
)
def test_auth_suffixes_are_retained_without_rewriting_headers(
    value: str, suffix: str | None
) -> None:
    pipe = Pipe()
    material = Credentials({"Authorization": value}, (), False)
    pipe.remember_credentials(material)
    assert pipe.container.credentials == material
    assert pipe.container.sensitive_values == ({value} if value else set()) | (
        {suffix} if suffix else set()
    )


def test_empty_credentials_do_not_clear_secrets_and_other_calls_are_isolated() -> None:
    first, second = Pipe(), Pipe()
    first.remember_credentials(Credentials({"Authorization": "Bearer first"}, ("declared",), True))
    before = set(first.container.sensitive_values)
    first.remember_credentials(Credentials({}, (), False))
    second.remember_credentials(Credentials({"Cookie": "session=second"}, (), False))
    assert first.container.sensitive_values == before
    assert second.container.sensitive_values == {"session=second", "second"}
    assert first.container.credentials == Credentials({}, (), False)


type Malformed = Literal[
    "headers_none",
    "headers_pairs",
    "header_key",
    "header_value",
    "values_none",
    "values_string",
    "values_list",
    "value_member",
    "refresh_int",
    "refresh_string",
]


@pytest.mark.parametrize(
    "case",
    [
        "headers_none",
        "headers_pairs",
        "header_key",
        "header_value",
        "values_none",
        "values_string",
        "values_list",
        "value_member",
        "refresh_int",
        "refresh_string",
    ],
)
def test_invalid_credential_fields_fail_atomically_with_fixed_diagnostic(case: Malformed) -> None:
    pipe = Pipe()
    pipe.container.sensitive_values.add("config-secret")
    previous = Credentials({"Authorization": "Bearer old-secret"}, ("old-secret",), True)
    pipe.remember_credentials(previous)
    owned = pipe.container.credentials
    before = set(pipe.container.sensitive_values)
    bad = Credentials({"Authorization": "Bearer must-not-stick"}, ("must-not-stick",), True)
    # Deliberately violate the frozen runtime boundary without pretending invalid data is typed.
    if case == "headers_none":
        object.__setattr__(bad, "headers", None)
    elif case == "headers_pairs":
        pairs: list[tuple[str, str]] = [("Authorization", "must-not-stick")]
        object.__setattr__(bad, "headers", pairs)
    elif case == "header_key":
        invalid_keys: dict[int, str] = {1: "must-not-stick"}
        object.__setattr__(bad, "headers", invalid_keys)
    elif case == "header_value":
        invalid_values: dict[str, int] = {"Authorization": 1}
        object.__setattr__(bad, "headers", invalid_values)
    elif case == "values_none":
        object.__setattr__(bad, "sensitive_values", None)
    elif case == "values_string":
        object.__setattr__(bad, "sensitive_values", "must-not-stick")
    elif case == "values_list":
        values: list[str] = ["must-not-stick"]
        object.__setattr__(bad, "sensitive_values", values)
    elif case == "value_member":
        object.__setattr__(bad, "sensitive_values", ("must-not-stick", 1))
    elif case == "refresh_int":
        object.__setattr__(bad, "refreshable", 1)
    else:
        object.__setattr__(bad, "refreshable", "yes")
    with pytest.raises(ValueError) as failed:
        pipe.remember_credentials(bad)
    assert str(failed.value) == "Invalid credential material"
    assert pipe.container.credentials is owned
    assert pipe.container.sensitive_values == before


class BrokenHeaders(Mapping[str, str]):
    def __getitem__(self, key: str) -> str:
        raise RuntimeError("private mapping failure")

    def __iter__(self) -> Iterator[str]:
        return iter(("Authorization",))

    def __len__(self) -> int:
        return 1


def test_provider_mapping_failure_is_fixed_and_keeps_previous_state() -> None:
    pipe = Pipe()
    pipe.remember_credentials(Credentials({}, ("existing",), False))
    owned = pipe.container.credentials
    with pytest.raises(ValueError, match="^Invalid credential material$"):
        pipe.remember_credentials(Credentials(BrokenHeaders(), ("new",), True))
    assert pipe.container.credentials is owned
    assert pipe.container.sensitive_values == {"existing"}


@pytest.mark.parametrize("prerequisite", [False, True])
async def test_real_authorization_refresh_segment_retains_exact_rejected_snapshot(
    prerequisite: bool,
) -> None:
    resolver = Resolver(("reject", "grant") if prerequisite else ("grant", "grant"))
    extractor = Extractor(())
    pipe = (
        Pipe.get(initial())
        .prepare(
            registry=Registry((ProviderFake(Policy(), Adapter(), resolver, extractor),)),
        )
        .estimate_input()
    )
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(401, stream=Bytes(b'{"denied":true}'))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        pipe.next_attempt()
        await pipe.authorize_once(resolver=resolver, client=client)
        first = pipe.container.credentials
        assert first is not None
        if not prerequisite:
            await pipe.exchange_once(client=client, extractor=extractor)
            assert not pipe.generation_retryable()
        assert pipe.may_refresh()
        pipe.spend_refresh().next_attempt()
        await pipe.authorize_once(resolver=resolver, client=client)
        assert resolver.rejected == [None, first]
        assert resolver.rejected[1] is first
        assert pipe.container.credentials is not first
        assert pipe.container.credentials == Credentials(
            {"Authorization": "Bearer grant-2"}, ("grant-2",), True
        )
        assert pipe.container.sensitive_values == {
            "config-secret",
            "grant-1",
            "Bearer grant-1",
            "grant-2",
            "Bearer grant-2",
        }
        assert not pipe.may_refresh() and not client.is_closed
    assert len(requests) == (0 if prerequisite else 1)
    assert extractor.calls == 0


@pytest.mark.parametrize(
    "status,expected",
    [(302, True), (401, False), (403, False), (408, True), (429, True), (503, True)],
)
async def test_real_exchange_status_is_classified_without_resending(
    status: int, expected: bool
) -> None:
    resolver, extractor = Resolver(("grant",)), Extractor(())
    pipe = (
        Pipe.get(initial())
        .prepare(
            registry=Registry((ProviderFake(Policy(), Adapter(), resolver, extractor),)),
        )
        .estimate_input()
    )
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            status, headers={"Location": "https://elsewhere.invalid"}, stream=Bytes(b"denied")
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        pipe.next_attempt()
        await pipe.authorize_once(resolver=resolver, client=client)
        await pipe.exchange_once(client=client, extractor=extractor)
        before = pipe.container.attempts
        assert pipe.generation_retryable() is expected
        assert pipe.container.attempts == before and pipe.container.attempt_count == 1
        assert not client.is_closed
    assert len(requests) == 1 and extractor.calls == 0
    assert requests[0].headers["Authorization"] == "Bearer grant-1"
    assert requests[0].url == "https://fixture.invalid/generate"
