from dataclasses import dataclass, field

import httpx

from ..response.extract.contracts import ExtractedResponse
from ..response.parse.contracts import Output as AdmittedContent
from ..transport.contracts import CapturedResponse, StatusCode
from ..transport.envelope.contracts import Output as Envelope
from .contracts import Failure, Input, Phase


@dataclass
class Container:
    input: Input | None = field(default=None, repr=False)
    response: httpx.Response | None = field(default=None, repr=False)
    captured: CapturedResponse | None = field(default=None, repr=False)
    envelope: Envelope | None = field(default=None, repr=False)
    extracted: ExtractedResponse | None = field(default=None, repr=False)
    admitted: AdmittedContent | None = field(default=None, repr=False)
    failure: Failure | None = field(default=None, repr=False)
    phase: Phase = "prepare"
    status: StatusCode | None = None
    dispatched: bool = False
    closed: bool = False
    close_failed: bool = False
    cancelled: bool = False
    started: float | None = None
    elapsed: float | None = None
