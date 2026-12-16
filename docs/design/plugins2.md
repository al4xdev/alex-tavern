# Plugins 2: package injection, Day-0 prerequisites and the plugin compiler

Owner-approved redesign (proposal `.plan/staging/1-Alex-Tavern-Plugins-2-*.r3.md`, approved
2026-12; task136 core parity closed first). It replaces the hook SDK (string hooks, `TurnHooks`,
input/output filter ports, `plugin_state`, schema extensions) with code injection into the
vertical pipelines. This document is the architectural contract; the typed contracts in
`backend_logic/plugins/**` are authoritative once written. Inventory of the old system and of the
nine hub plugins: `.dumps/plugins2/inventory.md` (local).

Plugins are trusted in-process code, not sandboxed. Permissions document access for review;
they are not enforced. Domain invariants (AGENTS.md) bind plugin code exactly as core code: no
model learns that a human drives a character, no internal id reaches a prompt or reader prose,
private thought stays private, audiences are never widened.

## 1. Principles

1. **Pure kernel.** Domain pipelines carry only what their own logic needs. No field, parameter,
   port or persisted value exists in a domain `Input`/`Container`/state only so a plugin can read
   or write it. The plugin *platform* (package admission, injection, lifecycle routes, asset
   serving, frontend entries, command and router collection points) is core infrastructure and is
   allowed.
2. **Mirrored tree.** A plugin's Python code lives at the same relative path as the core package
   it adds to, overrides or wraps. `meu_plugin/backend_logic/roles/director/prompts/user/` is read
   as "this plugin acts on `backend_logic.roles.director.prompts.user`".
3. **One semantics, two projections.** The runtime import injector and the developer compiler
   apply the same plan: the compiler writes the merged tree to disk (for VS Code and mypy), the
   runtime installs it through `sys.meta_path`. A behavior that differs between them is a bug.
4. **Day-0 prerequisites carry cross-cutting data.** Operation scope (session, turn, operation,
   viewer), model access for plugins and the configured language are provided by prerequisite
   plugins that other plugins require, never by widening core contracts.

## 2. Package format

```
<plugin-root>/
  plugin.json                 # recipe, strict schema below
  backend_logic/...           # mirrored Python packages (add / override / wrap)
  backend_frontend/...        # same, for the HTTP application
  frontend/...                # browser modules and assets (optional)
  tests/...                   # plugin tests, run inside the compiled workspace (optional)
```

`plugin.json`, `schema_version` 2, exact keys (unknown or missing required keys reject):

| key | type | rule |
|---|---|---|
| `schema_version` | int | `2` |
| `id` | str | `^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$` |
| `namespace` | str | `^[a-z][a-z0-9_]*$`; unique among active plugins; names generated modules |
| `name`, `description`, `license` | str | non-empty (`description` may be empty) |
| `version` | str | strict SemVer 2.0 |
| `authors` | list[str] | non-empty |
| `requires` | list[{`id`, `version`}] | required plugins, SemVer constraint (`* >= <= > < ^ ~ =`, comma-joined) |
| `order` | {`before`: list[id], `after`: list[id]} | optional soft edges between wrappers of the same target |
| `permissions` | list[str] | closed vocabulary: `model.call`, `network`, `storage.write`, `config.read`, `config.write`, `session.state.write`, `provider.register`, `routes`, `commands`, `frontend.dom.mount`, `frontend.provider.register`, `frontend.action.register`, `frontend.command-renderer.register`, `frontend.app.register`, `unsafe` |
| `injections` | list[Injection] | may be empty (frontend-only plugin) |
| `settings` | list[{`key`, `type`:"boolean", `label`:{`en`, `pt-BR`?}, `default`}] | generic Plugin Center form |
| `frontend` | {`entry`: str} or null | package-relative ES module exporting `activate(sdk)` |
| `python` | {`dependencies`: list[str]} | extra wheels, installed into the plugin environment |

`Injection` = `{"target": "<dotted package>", "mode": "add" | "override" | "wrap", "on_error": "abort" | "fallback"}`
(`on_error` only for `wrap`, default `"abort"`).

Package admission rejects: absolute/`..` paths, symlinks, files outside `plugin.json`, the
declared injection directories, `frontend/` and `tests/`; Python files in an injection directory
that the mode does not allow; targets outside `backend_logic.`/`backend_frontend.`; targets inside
the platform's own boot closure (`backend_logic.plugins.*`, `backend_logic.storage.*`,
`backend_frontend.http.boot`,
`backend_frontend.http.supervisor`, and every module already imported when injection is
installed).

Package digest: installed archives are keyed by the SHA-256 of the archive bytes; a source
directory (development, bundled catalog) is packed deterministically (sorted paths, fixed
timestamps and modes) and keyed by the digest of that archive, so the same tree always has the
same digest.

## 3. Injection semantics

For a target package `P` (path `P/` inside the plugin):

- **add**: `P` must not exist in core and its parent must exist (in core or added by a required
  plugin). The plugin directory `P/` (with `__init__.py`) becomes the package. Two plugins adding
  the same `P` conflict.
- **override**: `P` must exist. Plugin files directly inside `P/` (`*.py`, no `__init__.py`, no
  subdirectories) shadow the same-named core modules of `P`; other core modules of `P` stay
  visible. Runtime: `P.__path__` is left untouched; the finder loads each overridden `P.m` from
  the winning plugin's file. (Overlay directories on `P.__path__` would also expose a plugin's
  `wrap.py` as `P.wrap` and could shadow a core module the workspace does not shadow.) Only the
  overridden modules, not `P` itself, must be unimported when injection is installed. Two
  plugins overriding the same file conflict unless one (transitively) requires the other; the
  dependent's file wins.
- **wrap**: `P.run` must exist and define `run`. The plugin provides `P/wrap.py` defining
  `wrap(original_run: F) -> F`, where `F` is the exact type of the core `run` (async stays async;
  the signature, including keyword-only parameters, is preserved). Wrappers compose inner to outer
  in plan order. Runtime: the wrap module is loaded as `P.run__wrap__<namespace>` (relative imports
  resolve inside `P`), `P.run.run` is replaced by the composition before any importer receives
  `P.run`, and the result's signature (names, kinds) must equal the original's or the plugin fails
  boot.

The compiled workspace writes the same composition statically: core `P/run.py` becomes
`P/run__core.py`, each `wrap.py` becomes `P/run__wrap__<namespace>.py`, and a generated `P/run.py`
re-exports `run__core` and binds `run = wrap_n(...wrap_1(core_run))`. mypy then checks every wrapper
against the real core types and every consumer against the wrapped type.

Plan order: required plugins first (inner), then `order.before/after`, then Experience order,
then plugin id. Cycles, missing/incompatible requirements and conflicts exclude the offending
plugins (journaled as `disabled_for_boot` with a reason); the rest still load.

Plugin-owned shared code goes in an **add** package, conventionally
`backend_logic/extensions/<namespace>/` (core ships `backend_logic/extensions/__init__.py` as the
plugin-owned namespace). Other plugins import it only if they require its owner.

### Failure policy (runtime guard around each wrapper)

- `abort` (default): an exception from the wrapper propagates like a core exception. The plugin
  stays enabled. Use it for required transformations (input/output translation must never be
  silently skipped).
- `fallback`: if the wrapper raises *before* calling `original_run`, the error is journaled
  (`crashed`), this plugin's `fallback` wrappers are bypassed for the rest of the process (its
  `abort` wrappers never are), and the call continues with `original_run`; if it raises *after* `original_run` returned, the error is
  journaled and re-raised (committed work is never replayed).
- Cancellation always propagates; overrides and adds have no guard (replaced code is the code).
- The guard and the signature check are runtime policy; the compiled workspace binds the plain
  composition, so there a fallback wrapper's error surfaces and mypy does the type checking.

### Boot and restart

Injection is process-wide, so activation changes need a restart. `backend_frontend/http/supervisor.py`
is the real parent process: it starts `backend_frontend/http/boot.py`, relaunches it when it exits
with the restart code, and otherwise exits with the child's status. The child:

1. reads active pointers (`{plugin_id, version, sha256, order}`; the cached path is derived),
   admits cached packages, plans and validates (syntax-compiles every plugin module); invalid
   plugins are excluded and journaled; missing setting defaults are written to the plugin config;
   `plugins/environment/` is appended (not prepended) to `sys.path` so plugin wheels cannot shadow
   the standard library or core dependencies;
2. installs the finder, then eagerly imports every target; if an import raises, it records which
   plugin's file raised (boot blame, keyed by the activation fingerprint), journals it and exits
   with the boot-retry code so the next boot excludes that plugin;
3. imports the server and serves, handing the boot report (loaded, disabled_for_boot, plan,
   bypassed fallbacks) to the HTTP application explicitly.

Exit codes: restart requested `75`, boot retry after blame `76`
(`backend_frontend/http/supervisor.py`); start the application with
`python -m backend_frontend.http.supervisor`. Plugin config writes are journaled, reads are not.

## 4. What leaves the core

The monolithic SDK is removed with every producer and consumer, no compatibility wrapper:
`backend_logic/plugins/{hooks,runtime,model,manifest}`, `TurnHooks` and every hook parameter of
the turn/beat/speakers/input/present/undo/compaction/restore/start/suggest pipelines, the
`InputFilter`/`OutputFilter` ports, `SessionState.plugin_state` and its wire/undo/draft handling,
compaction `plugin_state_delta` and restore conflict resolvers, `SchemaExtension` and
`DirectorBeatProposal.extensions`, `PluginHostView`/`plugin_host`/`turn_hooks` in the HTTP
dependencies, the no-op hook bindings in `app.py`, and the old plugin tests. Removing persisted
fields bumps `SESSION_SCHEMA_VERSION` with a history entry.

Kept because they are core behavior, not plugin plumbing: per-viewer projection before
presentation; the committed-turn presentation retry (a presentation run may fail after commit,
for example when wrapped, and the canonical result is retained for retry); mapping a failure
during input resolution to the existing input boundary error before commit.

Collection points the platform provides (each a plain `run.py` that plugins wrap):

| seam | run | core result |
|---|---|---|
| built-in providers | `backend_logic.runtime.providers.builtin` | `(Llama(), DeepSeek())` |
| plugin HTTP routers | `backend_frontend.http.extensions` | `()`; mounted at `/plugins/<id>` before the static catch-all |
| backend commands | `backend_logic.commands.registry` | `()` |

Every domain stage a former hook touched must remain a wrappable `run.py` whose output is already
viewer-projected where the hook was post-projection. `docs/design/plugin-seams.md` lists, for each
former hook, the run that replaces it and what a wrapper sees.

## 5. Day-0 prerequisite plugins (`plugins/` in this repository)

- `dev.alex-tavern.scope` (namespace `scope`): wraps each operation entry run (turn, suggestions,
  history/state/reader reads, openings, setup, undo, compaction, commands) and sets a
  `ContextVar` with the operation scope (session id, turn number, operation id, operation kind,
  viewer). Exposes `current()` and per-operation typed slots so a plugin can carry a value between
  its own wrappers of the same operation.
- `dev.alex-tavern.model` (namespace `model`, requires scope): captures the runtime model binding
  (it wraps the application run only to note which application serves; the binding itself is
  captured at the first plugin model call of each operation and reused for the rest of that
  operation, possibly while the session lock is held; exactly one application per process is
  required) and exposes one structured-JSON call for plugins
  through the core logical call, with observation `session_id`, `turn_number` and agent
  `plugin:<id>` from the scope, evidence in the session journal and the `model.call` access event.
- `dev.alex-tavern.language` (namespace `language`, requires scope): exposes the configured
  application language from the runtime configuration.

## 6. Lifecycle and HTTP

Data layout under the data root, as in the original: `plugins/cached/<id>/<version>/<sha256>/`
(immutable), `plugins/started/<id>.json` (activation pointer with order), `plugins/config/<id>.json`,
`plugins/storage/<id>/`, `plugins/environment/`, `plugins/events.jsonl` (redacted journal), and
`experiences/*.json`. Routes keep the original wire (inventory §2) so the unchanged Plugin Center,
plugin runtime and API module work: `/plugins` status (inventory, loaded entries with
`frontend_url`, `disabled_for_boot`, settings contributions, commands), events, observe, config
GET/PUT, install, install-upload, inspect-upload, catalog, catalog install/update, activate,
deactivate, uninstall, restart, assets, Experiences list/assets/PUT/activate, `/commands` and
command execution under the session lock.

The curated catalog is bundled: the official Plugins 2 sources in `plugins/` plus the
Experiences in `plugins/experiences/`. The remote hub repository still publishes the retired API
and is not synced; its migration needs the sibling repository and owner Git authorization.
First start activates the default Experience from the bundled catalog.

## 7. Compiler and authoring tools

`tools/plugins/cli.py` (`scaffold`, `validate`, `pack`, `compile`, `check`, `test`): `compile`
projects core plus required plugins plus the plugin into a workspace directory using the same
planner; `check` runs mypy strict there; `test` runs the plugin's `tests/` there. The official
plugins are type-checked and tested this way as part of the repository gates.

## 8. Official plugins

| old plugin | Plugins 2 shape |
|---|---|
| openrouter | add a provider package, wrap the built-in provider seam; frontend adapter |
| grok_supergrok, codex_oauth | provider + OAuth manager in their storage space + router via the router seam + frontend adapter |
| grammar_tools | wrap input resolution (requires scope, model) |
| conversation_translator | wrap input resolution and each viewer-projected presentation run (`on_error: abort`); per-session cache in its storage, scoped by viewer |
| character_converter | wrap the command seam (requires scope, model) |
| dynamic_character_presence | wrap Director schema, context and response admission; public names only, never internal ids or a controlled-character marker; frontend panel |
| suggestion_preloader, theme_creme | frontend entry only |
