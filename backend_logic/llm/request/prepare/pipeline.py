from copy import deepcopy
from typing import Self

from ..contracts import (
    Adapter,
    AdapterInput,
    BoundRequest,
    Fresh,
    Input,
    JsonSchema,
    JsonSchemaEnvelope,
    MessageError,
    Output,
    PreparationError,
    Recorded,
)
from ..messages.policy.contracts import Input as PolicyInput
from ..messages.policy.run import run as apply_policy
from ..schema_envelope.encode.run import run as encode_schema_envelope
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def require_adapter(self, *, adapter: Adapter) -> Self:
        if self.container.input is None:
            raise RuntimeError("request preparation requires input")
        if adapter.name != self.container.input.target.provider:
            raise PreparationError("provider_mismatch")
        return self

    def instruct(self, *, punctuation_instruction: str) -> Self:
        """Fresh only: require positive budget and detached message records; empty input is legal.

        Source policy: append language instruction only when language is nonempty;
        always include passed punctuation instruction. Append to first system message
        or prepend a system message; do not duplicate the exact instruction block.
        Preserve other message roles/order/content, no narrative or control metadata.
        Prior viewer projection/agency/privacy is a caller precondition, not proven here.
        """
        initial = self.container.input
        if not isinstance(initial, Fresh):
            raise RuntimeError("instructions require fresh input")
        if (
            isinstance(initial.output_tokens, bool)
            or not isinstance(initial.output_tokens, int)
            or initial.output_tokens <= 0
        ):
            raise PreparationError("preparation_failed")
        instruction = (
            f"\n- Always respond and write in {initial.language}." if initial.language else ""
        )
        instruction += "\n- " + punctuation_instruction
        try:
            self.container.messages = apply_policy(PolicyInput(initial.messages, instruction))
        except MessageError:
            raise PreparationError("preparation_failed") from None
        return self

    def encode_schema(self) -> Self:
        if not isinstance(self.container.input, Fresh) or self.container.messages is None:
            raise RuntimeError("schema encoding requires fresh instructed messages")
        if isinstance(self.container.input.response, (JsonSchema, JsonSchemaEnvelope)):
            self.container.schema_envelope = encode_schema_envelope(self.container.input.response)
        self.container.schema_processed = True
        return self

    def adapt(self, *, adapter: Adapter) -> Self:
        if (
            not isinstance(self.container.input, Fresh)
            or self.container.messages is None
            or self.container.schema_processed is None
        ):
            raise RuntimeError("adaptation requires fresh prepared semantics")
        try:
            self.container.candidate = adapter.prepare(
                AdapterInput(
                    self.container.input.target,
                    self.container.messages,
                    self.container.input.response,
                    self.container.schema_envelope,
                    self.container.input.output_tokens,
                )
            )
        except Exception:
            raise PreparationError("preparation_failed") from None
        return self

    def take_recorded(self) -> Self:
        """Recorded only: take supplied candidate without instructions/encoding/adaptation.

        No archive loads, replay edits, OAuth setup or trust inference. Caller has already
        admitted the record and authorized the operation; this run only prepares data.
        """
        if not isinstance(self.container.input, Recorded):
            raise RuntimeError("recorded preparation requires recorded input")
        self.container.candidate = self.container.input.request
        return self

    def detach_candidate(self) -> Self:
        """Copy known candidate fields/wire JSON into owned prepared data, no config reload.

        Require positive effective budget and coherent shape; preserve exact recorded
        body values (not a claim about HTTP serialization bytes). Do not restore stale
        settings or reconstruct recorded payload from current schema/messages.
        """
        candidate = self.container.candidate
        if candidate is None:
            raise RuntimeError("detachment requires a prepared candidate")
        if (
            isinstance(candidate.output_tokens, bool)
            or not isinstance(candidate.output_tokens, int)
            or candidate.output_tokens <= 0
        ):
            raise PreparationError("inconsistent_request")
        # Body fields belong to the provider; verification must inspect the detached
        # wire data, not rebuild it from our semantic response contract.
        self.container.prepared = deepcopy(candidate)
        return self

    def verify(self, *, adapter: Adapter) -> Self:
        if self.container.input is None or self.container.prepared is None:
            raise RuntimeError("verification requires detached prepared request")
        if self.container.prepared.target != self.container.input.target:
            raise PreparationError("inconsistent_request")
        try:
            adapter.verify(self.container.prepared, target=self.container.input.target)
        except Exception:
            raise PreparationError("inconsistent_request") from None
        self.container.verified = True
        return self

    def materialize(self) -> Output:
        """Require verified request; retain ORIGINAL semantic response contract unchanged.

        BoundRequest proves this preparation stage only: no token-count context budget,
        credentials, grant, generation dispatch or provider support proof from types.
        """
        if (
            self.container.input is None
            or self.container.prepared is None
            or self.container.verified is not True
        ):
            raise RuntimeError("materialization requires a verified prepared request")
        return Output(BoundRequest(self.container.prepared), self.container.input.response)
