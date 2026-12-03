# Application resource ownership

This composition is not a mounted HTTP application, a plugin loader, or a narrative Runner. Source anchors: `src/main.py:105–147,507,618,645,684,968–981`; `src/plugins/sdk.py:148–204`; `src/llm/adapters/registry.py:11–14` in the preserved original. Never import that source as a fallback.

## Ownership and order

`application.run(Input(RuntimePaths), ...)` owns one resource lifetime:

1. Construct `FileStore`, one process/loop `LockRegistry`, and the configuration `RLock`. The caller supplies existing, private, absolute roots; discovery/creation is not hidden here.
2. Run the real Experience bootstrap with explicit Installer/Reporter/clock ports. Deferred installation still permits boot; marker I/O failures retain their existing semantics.
3. Construct the trusted plugin owner. Give boot fresh ready builtin instances in source order: llama.cpp, then DeepSeek. Await failed-setup cleanup **before receiving final provider membership**. Configuration must not use a snapshot taken before those awaited callbacks finish.
4. Load/create admitted configuration through the existing locked persistence owner, then select detached active configuration.
5. Construct the shared AsyncClient once. The default constructor has **no arguments or base URL**; no provider-specific client, credential lookup or model generation is introduced. An injected factory transfers ownership of the returned client, not a borrowed external client.
6. Bind evidence through EvidenceFactory using this exact FileStore/LockRegistry, without I/O or independently owned resources. Build RuntimeState, retain it, then bind the plugin host once. Frontend routing/mounting and app-state publication belong inside this lifetime after host binding, before traffic; they are not implemented here.
7. On exit or partial failure, attempt plugin shutdown before client closure. Nested `finally` attempts client closure even if plugin shutdown raises or is cancelled. Invalidate availability before awaiting client close.

Constructor failure before returning an object leaves its internal cleanup with that constructor. Exceptions/cancellation and their chains remain private. No rollback, cleanup retry, shielding, cleanup-callback exactly-once guarantee, or guaranteed successful physical closure is claimed. A plugin shutdown may still use the live client before returning; the plugin owner must finish its own resource work.

Installer, PluginFactory/Plugins and EvidenceFactory/Sink remain explicit ports. Evidence binding happens after resource construction, so it needs no deferred global host, parallel lock registry or prebound duplicate store. There is no empty-success production plugin loader or durable journal implementation disguised behind them. Default imports acquire no application resources.

## Capture versus current configuration

`capture.run(runtime)` holds the configuration lock, retains one current publication pointer, snapshots its active defaults, and returns a ModelBinding. It borrows the same client, provider objects, evidence sink and lifetime token. Capture at **operation entry, before waiting for the session lock**. The eventual hook context receives that binding, not a lookup of the mutable current host.

`configure.run(submission, runtime=...)` holds the same RLock across the actual file update, preparation of a complete ConfigurationBinding, and one pointer replacement. Existing operations keep their old detached defaults. Client, plugins, store, session locks and evidence sink are not recreated; host is not rebound. Disk publication precedes memory publication: failures retain known creation/replacement receipts and whether the runtime pointer was replaced. There is no automatic rollback or retry. Its receipt-only Output is private, **not** the public `/config` response.

`runtime.model.run(input, binding=...)` derives model/base/thinking from those captured defaults, including explicit empty values, and invokes the existing logical-call owner once. Request, observation and retry budget remain its caller's inputs. Logical call still owns defensive snapshots, selected provider identity, credentials, evidence and retries. This configured Fresh-call owner does not implement SDK admission/permission auditing, archived replay, role contexts or response-domain acceptance.

### Explicit changes and limitations

- Source config PUT wrote stored/server/Runner fields separately while readers did not acquire its writer lock. New cooperating readers/writers use a complete binding pointer and one lock; this intentionally fixes mixed-field visibility. Runtime retains no mutable GameState and no compatibility Runner object; the narrative operation families remain to be reconstructed.
- Registry membership is immutable per captured binding, not deep freezing of provider/plugin state. Restoring membership cannot roll back arbitrary plugin effects. Builtins are constructed per runtime rather than as import-time globals.
- Availability rejects new captures/config changes/configured calls after teardown begins closing the client. The source left a stale host accessible with a closed client; the new rejection is explicit.
- A binding is a **borrow within the enclosing lifetime**, not reference counting. The application caller must finish/cancel and await active operations before exiting, and must not mutate client base/transports/hooks while borrowed. No drain, cancellation-resistant shutdown, cross-process coordination or session-lock acquisition is implemented here.
- Scope types do not prove session existence, agency, privacy, hook permission, or transaction ownership. All reads/mutations still require the shared per-session lock and an owning domain operation.
- Config/public, HTTP mounts/routes, plugin preparation/dispatch, SDK schema envelopes, journal persistence, roles/contexts and final turn orchestration remain separate missing work. Component tests do not establish application parity.
