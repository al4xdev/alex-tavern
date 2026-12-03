import math
from collections.abc import Callable
from copy import deepcopy
from typing import Self

import httpx

from ..credentials.contracts import Credentials
from ..request.contracts import AbsoluteEndpoint, BoundRequest
from ..response.extract import run as extracting
from ..response.extract.contracts import ExtractionError, Extractor
from ..response.extract.contracts import Input as ExtractionInput
from ..response.parse import run as parsing
from ..response.parse.contracts import Input as ParsingInput
from ..transport.capture import run as capturing
from ..transport.contracts import ByteCount, StatusCode
from ..transport.envelope import run as enveloping
from ..transport.envelope.contracts import Input as EnvelopeInput
from .container import Container
from .contracts import Input, Output, Recovery, StatusFailure


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        # Copy known mutable wire/schema/header fields before yielding. A plugin-owned
        # arbitrary Mapping is not assumed to support generic deepcopy.
        pipe.container.input = Input(
            initial.observation,
            BoundRequest(deepcopy(initial.request)),
            deepcopy(initial.response),
            Credentials(
                dict(initial.credentials.headers),
                tuple(initial.credentials.sensitive_values),
                initial.credentials.refreshable,
            ),
            initial.timeout,
        )
        return pipe

    def begin(self, *, clock: Callable[[], float]) -> Self:
        self.container.started = clock()
        return self

    def require_extractor(self, *, extractor: Extractor) -> Self:
        if self.container.input is None:
            raise RuntimeError("Provider coherence requires exchange input")
        if extractor.name != self.container.input.request.target.provider:
            raise ExtractionError("provider_mismatch")
        return self

    async def open_response(self, *, client: httpx.AsyncClient) -> Self:
        """Require private snapshotted input and begin; exactly ONE generation send.

        Validate observation before effects: nonblank session/agent, exact int turn>=0,
        attempt>=1, declared semantic guard reason, optional operation_id str; positive timeout,
        no bool. Build POST from BoundRequest destination/body and credential headers.
        AbsoluteEndpoint uses its URL; ClientRelativeEndpoint uses owner client's base,
        no invented base or credential fallback. Supply timeout at build_request.
        Phase prepare covers building; set dispatched=True and phase dispatch immediately
        BEFORE await client.send(auth=None,stream=True,follow_redirects=False).
        Disable client auth flows that could alter credentials or send another POST.
        Store response/status immediately; no parsing/status raise/redirect/retry/journal.
        Auth/budget/adapter coherence are caller preconditions, not inferred from HTTP.
        """
        container = self.container
        initial = container.input
        if (
            initial is None
            or container.started is None
            or container.phase != "prepare"
            or container.dispatched
            or container.response is not None
        ):
            raise RuntimeError("Dispatch requires a begun, undispatched exchange")
        observation = initial.observation
        if (
            not isinstance(observation.session_id, str)
            or not observation.session_id.strip()
            or not isinstance(observation.agent, str)
            or not observation.agent.strip()
            or type(observation.turn_number) is not int
            or observation.turn_number < 0
            or type(observation.attempt) is not int
            or observation.attempt < 1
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
            raise ValueError("Invalid exchange observation")
        if (
            type(initial.timeout) not in (int, float)
            or not math.isfinite(initial.timeout)
            or initial.timeout <= 0
        ):
            raise ValueError("Invalid exchange timeout")
        destination = initial.request.destination
        if isinstance(destination, AbsoluteEndpoint):
            url = httpx.URL(destination.url)
            if not url.is_absolute_url:
                raise ValueError("Exchange destination must be absolute")
        else:
            url = httpx.URL(destination.path)
            # A relative destination cannot smuggle another authority past the client lease.
            if url.scheme or url.host or url.netloc:
                raise ValueError("Exchange relative destination must not name an authority")
            # Preserve HTTPX's client-relative append semantics, without merging its
            # ambient params, headers or cookie jar (which responses can populate).
            url = client.base_url.copy_with(
                raw_path=client.base_url.raw_path + url.raw_path.lstrip(b"/")
            )
        if url.username or url.password:
            raise ValueError("Exchange destination must not contain URL credentials")
        extensions: dict[str, dict[str, float | None]] = {
            "timeout": httpx.Timeout(initial.timeout).as_dict()
        }
        request = httpx.Request(
            "POST",
            url,
            json=initial.request.body,
            headers=initial.credentials.headers,
            extensions=extensions,
        )
        if not request.url.is_absolute_url:
            raise ValueError("Exchange requires an absolute built request URL")
        container.phase = "dispatch"
        container.dispatched = True
        container.response = await client.send(
            request, auth=None, stream=True, follow_redirects=False
        )
        container.status = StatusCode(container.response.status_code)
        return self

    async def capture_response(self) -> Self:
        if self.container.response is None:
            raise RuntimeError("Capture requires an opened response")
        self.container.phase = "capture"
        self.container.captured = await capturing.run(self.container.response)
        return self

    def check_status(self) -> Self:
        if self.container.captured is None:
            raise RuntimeError("Status admission requires a captured response")
        self.container.phase = "status"
        status = self.container.captured.status
        if not 200 <= status < 300:
            self.container.failure = StatusFailure(status)
        return self

    def decode_envelope(self) -> Self:
        if self.container.input is None or self.container.captured is None:
            raise RuntimeError("Envelope requires prepared request and captured response")
        if self.container.failure is not None:
            raise RuntimeError("Failed HTTP status cannot reach envelope admission")
        self.container.phase = "envelope"
        self.container.envelope = enveloping.run(
            EnvelopeInput(self.container.captured, self.container.input.request.envelope)
        )
        return self

    def extract_content(self, *, extractor: Extractor) -> Self:
        if self.container.input is None or self.container.envelope is None:
            raise RuntimeError("Extraction requires admitted provider envelope")
        self.container.phase = "extract"
        self.container.extracted = extracting.run(
            ExtractionInput(self.container.input.request.target.provider, self.container.envelope),
            extractor=extractor,
        )
        return self

    def admit_content(self) -> Self:
        if self.container.input is None or self.container.extracted is None:
            raise RuntimeError("Content admission requires provider extraction")
        self.container.phase = "admit"
        self.container.admitted = parsing.run(
            ParsingInput(self.container.extracted.content, self.container.input.response)
        )
        return self

    async def close_response(self) -> Self:
        """Close obtained response on EVERY path; never close the owner client.

        No response means no close needed, closed stays False. Otherwise await aclose
        even after capture/status/extraction/admission failure or cancellation; set closed
        True only after successful completion. Keep original phase for failure diagnosis.
        No retries, second iterator, journal, exception swallowing or output replacement.
        The run records close failure separately so it cannot hide earlier effect data.
        """
        if self.container.response is not None:
            await self.container.response.aclose()
            self.container.closed = True
        return self

    def finish(self, *, clock: Callable[[], float]) -> Self:
        if self.container.started is None:
            raise RuntimeError("Exchange timing requires begin")
        self.container.elapsed = clock() - self.container.started
        return self

    def recovery(self) -> Recovery:
        if self.container.input is None:
            raise RuntimeError("Recovery requires exchange input")
        return Recovery(
            self.container.input.observation,
            self.container.phase,
            self.container.dispatched,
            self.container.status,
            ByteCount(len(self.container.captured.body))
            if self.container.captured is not None
            else None,
            self.container.elapsed,
            self.container.closed,
            self.container.close_failed,
            self.container.captured,
            self.container.extracted,
            self.container.admitted,
            self.container.failure,
        )

    def materialize(self) -> Output:
        if (
            self.container.captured is None
            or self.container.extracted is None
            or self.container.admitted is None
            or not self.container.closed
        ):
            raise RuntimeError("Exchange requires admitted content and completed response close")
        if (
            self.container.failure is not None
            or self.container.cancelled
            or self.container.close_failed
        ):
            raise RuntimeError("Failed exchange cannot materialize success")
        return Output(
            self.container.captured,
            self.container.extracted,
            self.container.admitted,
            self.recovery(),
        )
