# One LLM exchange, not the logical call owner

`run.run` performs one prepared, externally authorized generation attempt using an owner-leased HTTPX client. It composes the actual capture, envelope, provider extraction, model-content parsing and structured-admission runs. Contracts and executable composition are the blueprint.

The caller owns agency/privacy projection, target/provider/client-base coherence, token budget, credentials, pre-dispatch evidence and sanitized post-attempt evidence. Input types do not prove these preconditions. Dispatch constructs a fresh request without inheriting ambient client headers, query parameters or cookies, including cookies populated by an earlier response. It disables auth flows and redirects and rejects URL userinfo without mutating client defaults. Runtime must still authorize the relative base and provide a stable transport/hooks without hidden retries.

- Text remains raw, including empty content. JSON is parsed once without repair; duplicate keys retain the last value. Finite JSON is required before structured admission.
- SSE opening/capture has a total timeout; JSON only has HTTPX phase timeouts. Native timeout and HTTPX request timeout remain distinct causes.
- Capture uses the accepted4MiB limit in **both** modes, an explicit change from source's unbounded nonstream capture. Failure is not truncation.
- Status precedes envelope/extraction. Provider terminal semantics belong to the extractor, not a universal DONE rule.
- Response closes on every obtained-response path; the owner client is not closed. Cancellation remains cancellation.
- Recovery contains owner-private effect/status/capture/candidate/admitted material where available. It is neither sanitized public data nor evidence of durable publication. Close/terminal failure must never trigger regeneration.

No retries, credential refresh, token counting, journal persistence, universal prose transformation, role/domain admission or runtime binding are implemented here. The new `llm/call` composes these accepted families with credential/retry budgets and typed evidence barriers; the old draft and its incompatible tests are archived, not a compatibility bridge. The sink remains an injected port, not a persistent journal or runtime.

Tests use MockTransport and actual child runs, including Fresh/Recorded, JSON/SSE, malformed/status/cancel/close failures and parsing boundaries. They establish mechanics, not model quality or application parity.
