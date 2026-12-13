# Alex Tavern 2

Alex Tavern rebuilt as nested vertical pipelines (task136). The HTTP wire, agent roles, product
capabilities and domain invariants of the original are preserved; internal contracts and the
persisted session schema were redesigned with every consumer updated. The code is the blueprint:
read [AGENTS.md](AGENTS.md), the [design guide](docs/design/vertical-pipelines.md) and its
[vocabulary appendix](docs/design/vocabulary.md) before contributing.

## Applications

- `backend_logic/`: domain-owned processing packages. Each public process has a `run.py`/`run`
  entrypoint, a visible `Pipe.get(...).transform(...).materialize()` composition and a local typed
  `self.container`.
- `backend_frontend/`: HTTP adaptation (`http/`) and the browser assets (`static/`). It calls the
  logical public entrypoints; it does not implement domain behavior.

Start locally with `./start.sh` (POSIX sh; needs uv). The first run installs (`uv sync`, then
boots once to activate the bundled default Experience and write configuration defaults) and
creates `.installed`; later runs start directly. Configuration, sessions, plugins and logs live
under `ROLEPLAY_DATA_DIR` (default `.data/`).

```sh
./start.sh                                  # install if needed, serve on 0.0.0.0:8889
./start.sh --host 127.0.0.1 --port 9000
./start.sh --install                        # install only
./start.sh --docker                         # pull and run the published image (data dir mounted)
```

`start.sh` runs `python -m backend_frontend.http.supervisor`, which relaunches the server child
on exit 75 (plugin/Experience restart) and 76 (boot retry after a plugin blame); the server reads
`HOST`/`PORT`. Delivery also includes the `Dockerfile` (same supervisor, port 8889, `/app/.data`
volume), `.github/workflows` with their composite actions in `.ci-cd/` (test gates below, GHCR
image, Android APK) and the Chaquopy shell in [.ci-cd/android](.ci-cd/android/README.md).

## Parity with the original

`tools/parity` drives the original and the reconstruction through the same HTTP scenarios against
a scripted fake LLM and compares effective LLM inputs, responses and persisted state. Every
remaining divergence is classified and cited in `tools/parity/classifications.json`: documented
redesigns (stable authorship instead of a "Player" speaker, session schema 36) and original bugs
that the reconstruction does not reproduce (the Historian receiving whispers and zone-limited
records). See [tools/README.md](tools/README.md).

Known gaps, outside that parity:

- Plugins: the lifecycle (install, activation, configuration, hub, Experiences, commands) and the
  official plugins are being rebuilt under the approved "Plugins 2" design. The old hook SDK is
  gone from the core; plugins wrap the seams listed in
  [docs/design/plugin-seams.md](docs/design/plugin-seams.md).
- Android: the packaging is retargeted but does not build yet: the HTTP layer needs pydantic 2,
  and no Android wheel of its native `pydantic-core` is available for Python 3.14.
- Owner tooling: the debug MCP server, replay, playtest, transcript, memory-analysis, cache-probe
  and plugin hub tools are rebuilt over the current API, journal and state codecs
  ([tools/README.md](tools/README.md)); the acceptance batteries and the watcher experiment are not.

## Development

Python 3.14 and uv. Default tests use temporary data roots and mocked provider traffic; they never
read or write the real `.data/` and never call a real provider.

```sh
uvx ruff check . && uvx ruff format --check .
.venv/bin/mypy backend_logic backend_frontend tests tools/parity tools/*.py
.venv/bin/pytest -q
```

Plugins: `.venv/bin/python tools/plugins/cli.py` (scaffold, validate, compile, check, test,
trace, pack); see [docs/design/plugin-authoring.md](docs/design/plugin-authoring.md).

`.data/` (runtime data) and `.dumps/` (reference snapshots, parity runs, scratch) are local and
ignored.
