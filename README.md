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

Start a local server (configuration, sessions and logs live under `ROLEPLAY_DATA_DIR`, default
`.data/`):

```sh
uv sync
HOST=127.0.0.1 PORT=8000 .venv/bin/python -m backend_frontend.http.server
```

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
- Delivery: `start.sh`, `Dockerfile` and the Android packaging still target the replaced backend.
- Owner tooling: the debug MCP server, playtest harness and plugin hub CLI were not
  reconstructed.

## Development

Python 3.14 and uv. Default tests use temporary data roots and mocked provider traffic; they never
read or write the real `.data/` and never call a real provider.

```sh
uvx ruff check . && uvx ruff format --check .
.venv/bin/mypy backend_logic backend_frontend tests tools/parity
.venv/bin/pytest -q
```

Plugins: `.venv/bin/python tools/plugins/cli.py` (scaffold, validate, compile, check, test,
trace, pack); see [docs/design/plugin-authoring.md](docs/design/plugin-authoring.md).

`.data/` (runtime data) and `.dumps/` (reference snapshots, parity runs, scratch) are local and
ignored.
