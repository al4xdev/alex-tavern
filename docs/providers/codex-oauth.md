# Codex OAuth provider (experimental, unpublished)

The plugin source is `../alex-tavern-plugins/plugins/codex_oauth/`.
Its plugin ID is `codex-oauth`; its Tavern provider key is `codex_oauth`.
Implementation, isolated checks and the authorized stream repair are recorded below.
Local version 0.1.1 is installed and one exact-payload live confirmation passed.
Quota, included billing, real refresh and general model quality remain **unverified**.
No operation below is authorized merely by reading this guide.

## Purpose and authorization boundary

The owner wants Codex as an explicitly selected alternative for **Tavern tests** when the
usual API is unavailable. This is a Tavern provider, not a switch of the DSH harness,
its coding model or its account. It cannot keep this agent running after harness quota
is exhausted. Grok remains the owner-selected operational default unless the owner
explicitly changes it. No automatic fallback, temporary switch or automatic restoration
of a provider is authorized by installing this plugin or reading this guide.

Plan 97 authorizes local implementation and isolated tests, not a real login, installation,
activation, backend restart or generation pilot. Obtain separate authorization for those
operations and a finite call count for each experiment. Login is human consent to a
connection, not unlimited permission to infer. Never fall back to a paid API key, private
ChatGPT endpoint, proxy or another provider on auth, quota or infrastructure failure.

## Official SIWC contract

This integration targets the official open-source Sign in with ChatGPT (SIWC) flow:

- [Registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in.md):
  first registration uses `dynamic_agent_client`, the app's consistent actual name and a
  stable per-host `ext_agent_host_id`. The issued client ID, not the registration sentinel,
  is used for code exchange and subsequent sign-ins. Do not borrow the Codex CLI client
  or import `~/.codex/auth.json`.
- Start the loopback listener before opening authorization. Use `127.0.0.1`, not
  `localhost`; preserve scheme/host/path between registrations and the exact callback URI,
  including port, within an attempt. Generate and check fresh PKCE S256, state and nonce.
  The authorization browser must run on the **backend host** so its loopback reaches that
  listener. A phone or remote browser reaches its own loopback, not the backend. Remote,
  headless and Android login are not supported by this proposed local flow without a
  separately approved design; there is no device-code or tunnel workaround here.
- Request identity scopes `openid profile email` and plan-use scopes
  `offline_access resource.invoke chatgpt.tokens.use.direct`, with resource
  `https://api.openai.com/v1`. Validate the ID-token signature using OpenAI JWKS, issuer,
  audience against the issued client ID, expiry and nonce. Check the token response's
  granted scopes, including plan-use permission, before inference. A callback scope string
  or valid identity alone does not establish permission. Keep new attempts separate from
  the active account; verify a returning account's identity before replacing its grant.
- [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference.md):
  obtain the account's current catalog from `https://api.openai.com/v1/models`; display
  visible model names and submit their slugs. Inference uses only the public
  `POST https://api.openai.com/v1/responses`, with **`stream: true` and `store: false`**.
  Consume SSE through `response.completed`. HTTP 200, text deltas or a closed connection
  alone are not success; reject errors, refusal, incomplete and truncated streams.
- [Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations.md):
  send the required context as an `input` array, using developer messages or `instructions`
  instead of explicit system message items. `max_output_tokens`, temperature, top_p and
  other listed fields are unsupported. HTTP continuation via `previous_response_id` is
  unsupported. Provider-neutral roles, privacy projection, ordering and local schema
  validation remain Tavern responsibilities, not new provider-specific narrative prompts.

These are protocol requirements, not observations of this account or implementation.
Official examples that export access tokens are not the Tavern credential-handling procedure.

## Output limits: local only, no remote budget

This route has **no supported remote `max_output_tokens` budget**. Do not send the field,
silently drop a requested remote budget or pretend the normal Tavern max-token setting
is enforced by OpenAI. Config, UI, replay and debug evidence must declare this capability
explicitly; requests requiring an enforced remote output-token cap must fail rather than
silently weaken the requirement.

Any local tokenization, timeout, stream/capture bound or cancellation is a local safeguard,
not a remote generation limit, spending cap or guarantee that canceled generation is free.
The stream deadline and 4 MiB capture limit were tested in isolated cases. The skill must not
use `--max-tokens` as a Codex output budget. No model, context size or included allowance
is assumed from a documentation example.

## Connection workflow, gated on validation

After the local package and boundaries have passed their checks, and only with owner
permission:

1. Pin the reviewed package version/SHA-256; import it in Plugin Center, activate and restart
   if required. Installation does not select the provider.
2. Open the Codex OAuth engine panel. Use **Continue with ChatGPT** and complete browser
   consent yourself on the backend host. Never paste passwords, cookies or tokens into chat.
3. Confirm the safe connection status and choose a model from the authenticated catalog.
   Saving the explicitly chosen engine settings, not login, selects `codex_oauth`.
4. Authorize a separate, finite test using the [replay skill](../../.agents/skills/codex-oauth-replay/SKILL.md).
   Account permission and remaining allowance must be checked independently of mechanical
   inference success.

Only the running backend may own the grant, issued client registration, verified identity
and stable host ID in the plugin's private SDK storage. Required protections include atomic
writes, owner-only files (0600), private parents (0700), per-grant locking, safe rotating
refresh and flow cancellation/expiry/shutdown. Auth recovery must be limited to at most one
per logical call; ambiguous rotating refresh must require reconnect rather than blind retry.
This is filesystem-protected plaintext, not an encrypted vault. Never read/export/import a grant for replay, copy it between hosts or
boot a second runtime over live storage. Tokens must not enter browser storage, public
config, logs, argv, environment variables, clipboard or tracked artifacts. Disconnect makes
one bounded attempt at the discovery-provided revocation endpoint, clears the selected
account's tokens and retains its verified account/client mapping and host ID. If remote
revocation is unconfirmed, the UI says so and links to ChatGPT Settings. This behavior was
tested with mocks, not the owner's live grant. Locks are process-local: use the supported
single-process backend only. No ID-token hint is exposed to browser JavaScript.

## Quota, billing and evidence

Availability, plan inclusion and the relationship to the native Codex quota bucket are
**unverified**. An unknown allowance is neither zero nor unlimited. Do not promise night-time
availability, reserve capacity, shared native Codex quota, no charges or unrestricted use.
Read only authorized, official metadata and owner-visible usage evidence; do not invent a
quota endpoint or infer a bucket mapping from unchanged/rounded/delayed counters.

A usage-limit failure can arrive after SSE starts, including
`subscription_sharing_usage_limit_exceeded` or `subscription_sharing_usage_unavailable`.
Abort new generation dispatch on quota/auth failure and record the error. No automatic
wait-and-retry, purchase/top-up, endpoint substitution or provider switch. Report already
in-flight attempts rather than hiding them. Sanitized before/after metadata is evidence of
what was reported, not a guarantee of billing inclusion or a shared Codex quota bucket.

## Validation status

**Observed offline on 2026-10-12, local package 0.1.0:** the authoring CLI
`uv run --no-sync python -m tools.plugin_author test ../alex-tavern-plugins/plugins/codex_oauth`
passed 56 plugin tests. These use synthetic tokens/JWT/SSE and temporary data roots, including
actual loopback callback HTTP and core boot/restart, OIDC failures, concurrent/cancelled
rotation, catalog, protected routes/redaction, and shared HTTP/curl-shaped Responses/replay.
No automated test reads or mutates real `.data/`.

The real Chromium/browser SDK boundary passed `tests/browser.mjs` with mocked local HTTP
and HTTPS blocked: pt-BR/en, model text safety, no automatic login/provider/model save,
retained unsupported budgets, logout/cancellation/hidden-panel cleanup and mobile viewport.
A separate core test exercised actual curl against a local synthetic SSE HTTP server.

The final core `uv run --no-sync pytest -x -q` passed 1,410 tests with two live tiers
deselected. Grok authoring regressions passed 69 tests. Mypy passed the project's canonical
targets; Ruff checks pass for integration-owned files. Repository-wide Ruff lint/format are
not clean in unrelated narrative/historical files; no unrelated reformatting was done.
These are execution summaries of offline cases, not quality/reliability measurements.

MCP validation passed. Two MCP packs returned identical SHA-256
`d641edd463c39e06731f5a35590f5b00f0864f475a43e677b8c014b26d6bcf82`.
The local installable ZIP is `.dumps/plugins/codex-oauth-0.1.0.zip`; no catalog was published.
The authoring runner now overlays manifest dependencies through uv without editing core
requirements. The MCP test attempt failed and reported a uv command without `--with`;
the current CLI runner reported manifest dependency arguments and supplied the successful
56-test result above. A previously loaded MCP handler is the working explanation, not a
validated recovery. Reloading that authoring process is separate from restarting Tavern.

Remaining mechanical limits: RS256 is the only accepted ID-token algorithm, unsupported
signing changes fail closed; numeric `earliest_refresh_at` is used when supplied. A failed
new dynamic registration does not retain the issued client without a verified identity.
Device/headless login and multi-process credential sharing are not implemented.

**Owner-authorized local installation on 2026-10-12:** the verified 0.1.0 ZIP above was
installed and activated through the protected API at `http://127.0.0.1:8889`, then loaded
by a supervised backend restart. `/plugins` lists `codex-oauth` 0.1.0; its frontend asset
returned HTTP 200. Protected `/oauth/status` returned HTTP 200, `no-store`, disconnected.
The active provider remained `grok_supergrok`. No OAuth flow, catalog request or inference
was initiated. Refresh the browser to discover the new engine panel.

## Authorized final-text repair, 2026-10-12

After the owner's human login, the translator's real recorded `gpt-6-luna` request was
replayed through server-owned curl. A completed `final_answer` message with schema-valid
JSON arrived in `response.output_item.done`, followed by successful `response.completed`
whose `output` was empty. Version 0.1.0 incorrectly extracted only that terminal snapshot.
The translator was the caller, not the faulty parser. An offline control reused the
identical captured stream: the immutable 0.1.0 adapter rejected it; the 0.1.1 adapter
extracted text that passed the original schema, without another network request.

Version 0.1.1 consumes finalized message events, requires one successful terminal gate,
filters explicit nonfinal phases and rejects refusal/incomplete/error/truncation,
duplicate finalizations, identity/index conflicts and contradictory populated snapshots.
This follows the [official Codex event consumer](https://github.com/openai/codex/blob/0c329ad2c9d5a2592128a1d536c66e16f9397e46/codex-rs/codex-api/src/sse/responses.rs#L353-L464),
not the Python SDK's missing/null snapshot reconstruction. Explicit empty terminal output
was observed in this SIWC fixture; it is not a general permission to override snapshots.

The old source session was deleted during preparation. With explicit consent,
a new, empty audit session and the protected kernel's explicit archived-source replay were
used; no old world was restored and no complete turn ran. Two logical/physical generations
total: one reproduced the parser error; one after installing 0.1.1 returned valid JSON.
Both used payload SHA-256
`f28af7613c45698ee70f55e11c01f274662420bb5a501dea32e6dca91d9ba427`,
the original production schema, endpoint and model. Audit revision/history/world remained
unchanged. Grok was restored as requested. Private evidence: `.dumps/replays/codex-empty/`.

The repaired package passed 133 isolated plugin tests; Grok regressions passed 69.
The exact scoped staged kernel export passed 1,385 tests (two live tiers deselected)
and mypy on 64 source files, without the concurrent narrative changes.
Two deterministic packs of `.dumps/plugins/codex-oauth-0.1.1.zip` matched SHA-256
`6c05c4cc2088c31254993be081454645fa021d71cb85457e4868fe884f206827`.
The kernel retains bounded, redacted decoded envelopes even on extraction failure;
the replay CLI accepts trusted exported evidence without restoring deleted sessions.

The broader concurrent worktree baseline stopped at a watcher counter assertion
(`watcher_last_intervention_tick`, expected 3, actual 0); 1,670 tests passed before that
failure. This is not a globally green worktree claim. No quota/billing bucket, real rotation,
general quality or reliability was established. No publication or remote push is authorized.
