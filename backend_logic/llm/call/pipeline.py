import asyncio
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import replace
from http.cookies import SimpleCookie
from typing import Self

import httpx

from backend_logic.runtime.providers.contracts import Registry
from backend_logic.runtime.providers.select.contracts import Input as SelectionInput
from backend_logic.runtime.providers.select.run import run as select_provider

from ..credentials.contracts import CredentialRejectedError, Credentials, Resolver
from ..credentials.resolve import run as authorizing
from ..estimate.run import run as estimate_prompt
from ..evidence.contracts import Input as EvidenceInput
from ..evidence.contracts import Phase, Sink
from ..evidence.prepare import run as evidence
from ..exchange import run as exchanging
from ..exchange.contracts import ExchangeCancelled, ExchangeError, StatusFailure, TransportFailure
from ..exchange.contracts import Input as ExchangeInput
from ..exchange.contracts import Observation as AttemptObservation
from ..request.contracts import Fresh as FreshRequest
from ..request.contracts import Recorded as RecordedRequest
from ..request.prepare import run as preparing
from ..response.extract.contracts import ExtractionError, Extractor
from ..response.parse.contracts import ContentError
from ..structured.admit.contracts import RootShapeError
from ..structured.value.contracts import ValueValidationError
from ..target import run as targeting
from ..target.contracts import Input as TargetInput
from ..transport.contracts import Header
from ..transport.envelope.contracts import EnvelopeError
from .container import Container
from .contracts import (
    AuthorizationReceipt,
    CallError,
    EvidenceError,
    Fresh,
    Input,
    Output,
    Recovery,
)


def _header_secrets(headers: Iterable[Header]) -> set[str]:
    """Collect standard credential material without exporting headers or guessing cookies."""
    secrets: set[str] = set()
    for header in headers:
        name, value = header.name.lower(), header.value
        if not value or name not in (
            "authorization",
            "proxy-authorization",
            "x-api-key",
            "cookie",
            "set-cookie",
        ):
            continue
        secrets.add(value)
        if name in ("authorization", "proxy-authorization"):
            parts = value.split(maxsplit=1)
            if len(parts) == 2 and parts[1]:
                secrets.add(parts[1])
        elif name in ("cookie", "set-cookie"):
            try:
                cookies = SimpleCookie()
                cookies.load(value)
                if not cookies:
                    raise ValueError("Invalid credential cookie header")
                for cookie in cookies.values():
                    # Morsel.value's external stub includes an untyped unset state.
                    decoded: object = cookie.value
                    if not isinstance(decoded, str):
                        raise ValueError("Invalid credential cookie header")
                    if decoded:
                        secrets.add(decoded)
            except Exception:
                # Refuse the evidence boundary rather than persist an unrecognized secret.
                raise ValueError("Invalid credential cookie header") from None
    return secrets


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        # Target's own child snapshots the provider extension through its typed port.
        pipe.container.input = Input(
            TargetInput(
                initial.target.defaults,
                initial.target.model,
                initial.target.api_base,
                initial.target.thinking_enabled,
            ),
            deepcopy(initial.request),
            initial.observation,
            initial.retries,
        )
        return pipe

    def prepare(self, *, registry: Registry) -> Self:
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Call preparation requires input")
        observation = initial.observation
        if (
            type(initial.retries) is not int
            or initial.retries < 0
            or not isinstance(observation.session_id, str)
            or not observation.session_id.strip()
            or not isinstance(observation.agent, str)
            or not observation.agent.strip()
            or type(observation.turn_number) is not int
            or observation.turn_number < 0
            or observation.guard_retry
            not in (
                "",
                "physical_action",
                "whisper_leak",
                "repetition",
                "suggestion_output",
                "hint_omitted",
            )
            or (
                observation.operation_id is not None
                and not isinstance(observation.operation_id, str)
            )
        ):
            raise ValueError("Invalid logical call metadata")
        # Select once for the whole logical call, not again after a retry/config switch.
        provider = select_provider(SelectionInput(initial.target.defaults.provider.name, registry))
        self.container.provider = provider
        self.container.configuration = targeting.run(initial.target, policy=provider)
        configuration = self.container.configuration
        self.container.sensitive_values.update(
            secret.value for secret in configuration.secrets.values() if secret.value
        )
        if isinstance(initial.request, Fresh):
            language = (
                configuration.application.language
                if initial.request.language is None
                else initial.request.language
            )
            self.container.prepared = preparing.run(
                FreshRequest(
                    configuration.target,
                    initial.request.messages,
                    initial.request.response,
                    initial.request.output_tokens,
                    language,
                ),
                adapter=provider,
            )
        else:
            self.container.prepared = preparing.run(
                RecordedRequest(
                    configuration.target, initial.request.request, initial.request.response
                ),
                adapter=provider,
            )
        return self

    def estimate_input(self) -> Self:
        """Source evidence estimates effective message contents, not complete model tokens.

        The source gateway has no context_max rejection. Trimming/automatic compaction
        belong to their prompt/turn owners; do not invent an exact global admission gate.
        """
        if self.container.prepared is None:
            raise RuntimeError("Prompt estimation requires effective prepared messages")
        self.container.input_estimate = estimate_prompt(
            self.container.prepared.request.effective_messages
        )
        return self

    def next_attempt(self) -> Self:
        self.container.attempt_count += 1
        self.container.authorization_error = None
        self.container.last = None
        self.container.result = None
        self.container.credentials = None
        self.container.scope = "credentials"
        return self

    def observation(self) -> AttemptObservation:
        if self.container.input is None or self.container.attempt_count < 1:
            raise RuntimeError("Attempt identity requires a started call attempt")
        item = self.container.input.observation
        return AttemptObservation(
            item.session_id,
            item.turn_number,
            item.agent,
            self.container.attempt_count,
            item.guard_retry,
            item.operation_id,
        )

    def remember_credentials(self, material: Credentials) -> Self:
        """Require concrete credential fields, detach mappings, retain all known secrets.

        Reject nonstring header keys/values or sensitive values and non-bool refreshable.
        No resolver calls here. Save an owned Credentials record. Accumulate nonempty
        declared values plus full Authorization/Proxy-Authorization/Cookie/Set-Cookie/
        X-Api-Key header values, auth scheme suffixes and standard parsed cookie values.
        Never remove old/config secrets during refresh. No logging/header mutation.
        """
        try:
            if (
                not isinstance(material, Credentials)
                or not isinstance(material.headers, Mapping)
                or not isinstance(material.sensitive_values, tuple)
                or type(material.refreshable) is not bool
            ):
                raise ValueError("Invalid credential material")
            headers = dict(material.headers)
            values = tuple(material.sensitive_values)
            if any(
                not isinstance(key, str) or not isinstance(value, str)
                for key, value in headers.items()
            ) or any(not isinstance(value, str) for value in values):
                raise ValueError("Invalid credential material")
        except Exception:
            # Even a failing provider-owned mapping cannot expose its exception text.
            raise ValueError("Invalid credential material") from None

        secrets = {value for value in values if value}
        secrets.update(_header_secrets(Header(name, value) for name, value in headers.items()))
        # Validate and derive everything before replacing the previous owned snapshot.
        self.container.credentials = Credentials(headers, values, material.refreshable)
        self.container.sensitive_values.update(secrets)
        return self

    async def authorize_once(self, *, resolver: Resolver, client: httpx.AsyncClient) -> Self:
        if self.container.configuration is None:
            raise RuntimeError("Authorization requires effective configuration")
        self.container.scope = "credentials"
        self.container.authorizations += (
            AuthorizationReceipt(
                self.container.attempt_count, "entered", self.container.rejected is not None
            ),
        )
        try:
            try:
                material = await authorizing.run(
                    self.container.configuration,
                    resolver=resolver,
                    client=client,
                    rejected=self.container.rejected,
                )
            except CredentialRejectedError as error:
                material = error.credentials
                self.container.authorization_error = "rejected"
            self.remember_credentials(material)
        except asyncio.CancelledError:
            self.container.authorizations = (
                *self.container.authorizations[:-1],
                replace(self.container.authorizations[-1], outcome="cancelled"),
            )
            raise
        except Exception:
            self.container.authorization_error = "failed"
            self.container.authorizations = (
                *self.container.authorizations[:-1],
                replace(self.container.authorizations[-1], outcome="failed"),
            )
        else:
            self.container.authorizations = (
                *self.container.authorizations[:-1],
                replace(
                    self.container.authorizations[-1],
                    outcome="rejected"
                    if self.container.authorization_error == "rejected"
                    else "granted",
                ),
            )
            if self.container.authorization_error is None:
                self.container.rejected = None
        return self

    async def exchange_once(self, *, client: httpx.AsyncClient, extractor: Extractor) -> Self:
        if (
            self.container.prepared is None
            or self.container.credentials is None
            or self.container.configuration is None
        ):
            raise RuntimeError("Exchange requires prepared request and granted credentials")
        self.container.scope = "exchange"
        try:
            self.container.result = await exchanging.run(
                ExchangeInput(
                    self.observation(),
                    self.container.prepared.request,
                    self.container.prepared.response,
                    self.container.credentials,
                    self.container.configuration.settings.llm_timeout_seconds,
                ),
                client=client,
                extractor=extractor,
            )
        except ExchangeCancelled as error:
            self.container.last = error.recovery
            self.container.attempts += (error.recovery,)
            raise
        except ExchangeError as error:
            self.container.last = error.recovery
        else:
            self.container.last = self.container.result.receipt
        self.container.attempts += (self.container.last,)
        return self

    def may_refresh(self) -> bool:
        material = self.container.credentials
        if material is None or not material.refreshable or self.container.refresh_used:
            return False
        if self.container.authorization_error == "rejected":
            return True
        last = self.container.last
        return (
            last is not None
            and not last.close_failed
            and isinstance(last.failure, StatusFailure)
            and last.failure.status == 401
        )

    def spend_refresh(self) -> Self:
        if not self.may_refresh() or self.container.credentials is None:
            raise RuntimeError("Credential recovery is not available")
        self.container.refresh_used = True
        self.container.rejected = self.container.credentials
        return self

    def generation_retryable(self) -> bool:
        """Classify known failed exchange only, never observer/auth/result/cleanup errors.

        Any close failure or admitted result => False. TransportFailure => True.
        Status: reject401/403; reject other4xx except408/429; other non2xx retryable,
        preserving source's non-4xx rule, not inventing redirect following.
        EnvelopeError only code=json retryable. ExtractionError only missing_key or
        json_payload. ContentError json/nonfinite retryable (finite-JSON contract is
        explicit new restriction); depth terminal. ValueValidationError/RootShapeError
        retryable. NativeTimeoutFailure and every *ResultError/internal => False.
        No counter mutation, sleep, send, error repr or inspection of arbitrary causes.
        """
        last = self.container.last
        if (
            last is None
            or self.container.result is not None
            or last.admitted is not None
            or last.close_failed
        ):
            return False
        failure = last.failure
        if isinstance(failure, TransportFailure):
            return True
        if isinstance(failure, StatusFailure):
            return not 200 <= failure.status < 300 and (
                not 400 <= failure.status < 500 or failure.status in (408, 429)
            )
        if isinstance(failure, EnvelopeError):
            return failure.code == "json"
        if isinstance(failure, ExtractionError):
            return failure.code in ("json_payload", "missing_key")
        if isinstance(failure, ContentError):
            return failure.code in ("json", "nonfinite")
        return isinstance(failure, (ValueValidationError, RootShapeError))

    async def record(self, phase: Phase, *, sink: Sink) -> Self:
        if (
            self.container.input is None
            or self.container.prepared is None
            or self.container.input_estimate is None
        ):
            raise RuntimeError("Evidence requires prepared logical call")
        self.container.evidence_scope = self.container.scope
        self.container.scope = "evidence"
        self.container.pending_phase = phase
        self.container.pending_evidence = None
        try:
            last = self.container.last
            if last is not None and last.captured is not None:
                self.container.sensitive_values.update(_header_secrets(last.captured.headers))
            self.container.pending_evidence = evidence.run(
                EvidenceInput(
                    self.observation(),
                    phase,
                    self.container.evidence_scope,
                    self.container.input.request.messages
                    if isinstance(self.container.input.request, Fresh)
                    else None,
                    self.container.prepared.request,
                    self.container.input_estimate,
                    self.container.last,
                    tuple(self.container.sensitive_values),
                    self.container.prepared.response,
                )
            )
            await sink.append(
                self.container.input.observation.session_id, self.container.pending_evidence
            )
        except Exception:
            raise EvidenceError(self.recovery()) from None
        self.container.scope = self.container.evidence_scope
        self.container.pending_phase = None
        self.container.pending_evidence = None
        return self

    async def record_cancelled(self, *, sink: Sink) -> None:
        if self.container.attempt_count < 1:
            return
        try:
            async with asyncio.timeout(0.1):
                await self.record("cancelled", sink=sink)
        except Exception, asyncio.CancelledError:
            # Cancellation is not delayed indefinitely and is never replaced by journal failure.
            return

    def recovery(self) -> Recovery:
        if self.container.input is None:
            raise RuntimeError("Call recovery requires input")
        return Recovery(
            self.container.input.observation,
            self.container.scope,
            self.container.attempt_count,
            self.container.refresh_used,
            self.container.authorizations,
            self.container.attempts,
            self.container.result,
            self.container.pending_phase,
            self.container.pending_evidence,
        )

    def fail(self) -> CallError:
        return CallError(self.recovery())

    def materialize(self) -> Output:
        if self.container.result is None or self.container.pending_phase is not None:
            raise RuntimeError(
                "Call result requires admitted exchange and completed evidence barrier"
            )
        self.container.scope = "complete"
        return Output(self.container.result, self.recovery())
