# Writing a Plugins 2 plugin

A practical guide to `tools/plugins/cli.py`, the plugin compiler and authoring CLI. The
architecture is normative in [plugins2.md](plugins2.md) (package format, injection semantics,
failure policy, boot). [plugin-seams.md](plugin-seams.md) says what each wrappable run receives
and may change. Where this guide and those documents disagree, they win; where they and the
typed contracts in `backend_logic/plugins/**` disagree, the code wins.

Plugins are trusted in-process code. The domain invariants in `AGENTS.md` bind plugin code
exactly as core code: no model learns that a human drives a character, internal ids never
reach a prompt or reader prose, private thought stays private, audiences are never widened.
Permissions in `plugin.json` document access for review; nothing enforces them.

## 1. The loop

```sh
.venv/bin/python tools/plugins/cli.py scaffold --id dev.example.hello --namespace hello \
    --out plugins/hello --wrap backend_logic.roles.director.beat.context \
    --add backend_logic.extensions.hello
.venv/bin/python tools/plugins/cli.py validate plugins/hello
.venv/bin/python tools/plugins/cli.py compile plugins/hello --out .dumps/ws-hello   # open in VS Code
.venv/bin/python tools/plugins/cli.py check plugins/hello     # mypy strict, core configuration
.venv/bin/python tools/plugins/cli.py test plugins/hello      # the plugin's tests/
.venv/bin/python tools/plugins/cli.py trace plugins/hello     # injection plan
.venv/bin/python tools/plugins/cli.py pack plugins/hello --out .dumps/hello.zip
```

Exit status: `0` success, `1` a check failed (lines prefixed `error:` or a `FAILED` gate),
`2` usage error. Every command except `scaffold` and `pack` accepts `--core-root DIR` (the core
tree to plan against, default this repository) and `--plugins-root DIR` (where `requires` entries
are looked up, default `<core-root>/plugins`); `scaffold` and `pack` accept `--core-root` only.

Every command reuses the platform packages (`backend_logic.plugins.package` admission and
packing, `ordering`, `inject.plan`, `project`). A workspace compiled here therefore has exactly
the plan the runtime boot would install, and an exclusion carries the same kind and message the
boot would journal.

## 2. Package layout

```
plugins/hello/
  plugin.json
  backend_logic/extensions/hello/__init__.py        # add: plugin-owned shared code
  backend_logic/roles/director/beat/context/wrap.py # wrap: mirrors the core package path
  frontend/index.js                                 # optional, exports activate(sdk)
  tests/test_hello.py                               # optional, runs in the compiled workspace
```

The tree mirrors the core: `backend_logic/roles/director/beat/context/wrap.py` acts on the
package `backend_logic.roles.director.beat.context`. Admission rejects anything else: files
outside `plugin.json`, the declared injection directories, `frontend/` and `tests/`; symlinks;
`..` paths; Python files a mode does not allow; targets outside `backend_logic.` /
`backend_frontend.`; and targets inside the platform boot closure (`backend_logic.plugins.*`,
`backend_logic.storage.*`, `backend_frontend.http.boot`, `backend_frontend.http.supervisor`,
and modules already imported when injection is installed). The exact `plugin.json` keys are the
table in plugins2.md section 2; unknown or missing required keys reject.

## 3. Choosing a seam

Start from the summary table of [plugin-seams.md](plugin-seams.md): each former hook maps to a
`run.py` you wrap, with its signature, sync/async kind and whether it sees projected (reader)
or canonical data. Collection points for contributions (plugins2.md section 4):

| contribution | wrap | append to |
|---|---|---|
| model provider | `backend_logic.runtime.providers.builtin` | `tuple[Provider, ...]` (same name replaces in place) |
| HTTP router | `backend_frontend.http.extensions` | `tuple[PluginRouter, ...]`, mounted at `/plugins/<id>` |
| backend command | `backend_logic.commands.registry` | `tuple[Command, ...]` |

A wrapper appends to what `original_run()` returns, so contributions appear in plan order.

## 4. Writing a wrapper (`mode: "wrap"`)

`scaffold --wrap TARGET` reads `TARGET/run.py` from the core and writes a `wrap.py` whose
`Run` protocol is the exact type of the core run: parameter names, kinds, annotations,
defaults, async-ness and `contextlib` context-manager decorators. The generated body forwards
every argument unchanged; edit it from there.

```python
from typing import Protocol

from .contracts import Input


class Run(Protocol):
    def __call__(self, initial: Input) -> tuple[str, ...]: ...


def wrap(original_run: Run) -> Run:
    def run(initial: Input) -> tuple[str, ...]:
        return original_run(initial)

    return run
```

Rules the boot enforces, and where each one is caught before boot:

- `wrap` is a plain top-level `def` taking the inner run and returning the new one. `validate`
  refuses a module without it or with `async def wrap`.
- The wrapper never imports `P.run` (its own target): it is loaded as `P.run__wrap__<namespace>`
  while `P.run` is being bound and receives that run as `original_run`. `validate` refuses
  `from .run import ...`, `from P.run import ...` and `import P.run`. Relative imports of the
  package's other modules (`from .contracts import Input`) resolve inside `P` in both
  projections.
- The returned run keeps the exact signature, keyword-only parameters included; async stays
  async. The runtime compares names and kinds at boot; `check` type-checks the composition
  `run = wrap(core_run)` in the compiled workspace, so a wrong type is reported at the
  generated `P/run.py` line (an `arg-type` error), with the workspace-to-source map printed below.
- `on_error` (`abort` default, or `fallback`) is runtime policy only: the compiled workspace binds
  the plain composition. Use `abort` for transformations that must never be silently skipped
  (input or output translation); see plugins2.md section 3 for `fallback`.

`scaffold` refuses, and writes nothing, when it cannot derive a correct wrapper: a generic
`run`, an unannotated parameter or return, a decorator other than contextlib's two, or a
signature that uses a name defined in `run.py` itself (no import of it works in both
projections). Write `wrap.py` by hand then, and let `check` type-check it.

## 5. Adds, overrides and requirements

- **add** (`--add backend_logic.extensions.<namespace>`): a new package whose parent exists.
  Put shared plugin code under `backend_logic/extensions/<namespace>/`; core never imports below
  `backend_logic.extensions`. Another plugin imports it only if it `requires` its owner.
- **override**: plugin files directly in `P/` shadow same-named core modules of `P` (no
  `__init__.py`, no subdirectories). Two plugins overriding the same file conflict unless one
  requires the other. `trace` shows which plugin wins each module.
- **requires**: `{"id": "...", "version": "^1.0.0"}`. During development the plugins root plays
  the role of activation pointers: each immediate subdirectory except `experiences/` is admitted
  and indexed by plugin id. A missing, ambiguous or incompatible requirement is reported with
  the directories that failed admission there; `compile`, `check` and `test` refuse a partial
  plugin set. Required plugins are inner in every wrap composition.

### Operation scope (`dev.alex-tavern.scope`)

A seam receives only its own arguments. For the session id, turn number, operation id, kind or
viewer, require `dev.alex-tavern.scope` (in `plugins/scope/`) and read
`backend_logic.extensions.scope.current()` (raises `ScopeUnavailableError` outside an
operation) or `current_or_none()`. To carry a value between your own wrappers of the same
operation, declare a module-level `Slot[T]("name")` and `set`/`get`/`is_set`/`clear` it; values
are dropped when the operation closes. `viewer` is the controlled character: program-only
knowledge that must never reach model-facing or reader text. plugin-seams.md section "Carrying
an extra Director field" is a worked example.

The other Day-0 prerequisites of plugins2.md section 5 live beside it: `plugins/model`
(`call_json(Request(...), plugin_id=...)` from `backend_logic.extensions.model`) and
`plugins/language` (`configured()`).

## 6. Frontend entry

`"frontend": {"entry": "frontend/index.js"}` (`scaffold --frontend`) names an ES module that
exports `activate(sdk)`. The plugin runtime (`backend_frontend/static/plugin-runtime.js`)
imports it once per loaded plugin and passes a frozen SDK: `pluginId`, `api`, `request(path,
options)` (to `/plugins/<id><path>`), `registerProviderAdapter`, `registerAction`,
`registerCommandResultRenderer`, `registerAppEntry`, `mount(slot, element)`, `ui`, `observe`
and `unsafe`, plus `hook(name, handler)` for the frontend hooks the core still runs:
`session.state`, `app.ready`, `turn.input`, `turn.output` and `setup.charCardHead` (see
`runHook` call sites in `app.js`, `composer.js`, `setup.js`). Read that file for the current
surface. Provider configuration and secrets stay
server-owned; never put them in browser storage.

## 7. Compiled workspace

`compile DIR --out WORKSPACE` writes core + required plugins + the plugin as the runtime would
inject them, plus the core `pyproject.toml`, the core test `conftest.py` (at the workspace
root) and the plugin's `tests/`. `WORKSPACE` must not exist or must be empty. For each wrapped
target `P`:

```
P/run.py               generated: run = wrap_n(...wrap_1(run__core.run)); do not edit
P/run__core.py         the core run.py
P/run__wrap__<ns>.py   each plugin's wrap.py, plan order
```

Open the workspace in VS Code to navigate and type-check against the real core. Edit the
plugin's sources, not the workspace, and recompile; `compile` prints every workspace path that
differs from the core with its source.

## 8. Checking and testing

- `check DIR` compiles to a temporary workspace and runs the repository `.venv` mypy there
  under the core configuration (strict, `disallow_any_explicit`), over `backend_logic`,
  `backend_frontend` and the plugin's tests. Errors in core files the plan does not change are
  flagged with a note: if the core alone fails mypy they are not the plugin's; otherwise a
  wrapped or overridden type broke a consumer.
- `test DIR` runs pytest on the plugin's `tests/` in a temporary workspace, `PYTHONPATH` set to
  the workspace only, `ROLEPLAY_DATA_DIR` inside it, and the core conftest denying network.
  Tests import the core normally and get the composed runs; exercise each wrapper with a typed
  input of its seam. A plugin without tests passes and says so.
- `check-all` runs both gates for every plugin directory under the plugins root with a shared
  mypy cache and prints a summary; the official plugins are gated this way.
- `python.dependencies` are not installed by the CLI; `check` and `test` use the repository
  `.venv` and print a note when the plugin declares dependencies.

Tests never use real `.data`, real providers or the network. Mock model calls with typed fakes.

## 9. Trace and pack

`trace DIR` prints the plan order (requirements first), every target with its add, override
winner (and what it shadows) or wrap layers inner to outer with `on_error`, and every exclusion
or conflict with the planner's reason.

`pack DIR --out FILE` admits the package and writes the platform's deterministic archive
(sorted paths, fixed timestamps and modes, bytecode caches excluded) and prints
`<sha256>  <FILE>`: the package digest the platform keys cached packages by. The archive cannot
be written inside the package.

## 10. Known limits

- The CLI does not install or activate plugins; that is the Plugin Center / lifecycle routes.
- The remote hub still publishes the retired API and is not synced (plugins2.md section 6).
- `on_error: fallback` and the boot signature check run only at runtime, not in the workspace.
