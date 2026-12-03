# Tools

## Differential parity harness

[`parity/`](parity/README.md) runs the reconstructed backend and an isolated copy of the
original side by side against a scripted fake LLM, captures every effective LLM input, HTTP
response and persisted state, and classifies each divergence: (a) reconstruction bug,
(b) documented redesign, (c) harness artifact, (d) original bug or invariant conflict.
It never calls a real provider.

```sh
.venv/bin/python tools/parity/parity.py --controls          # all scenarios plus controls
.venv/bin/python tools/parity/parity.py --scenario turma    # one scenario
```

Reports are written to `.dumps/parity/` (local, untracked).

## Recorded-session replay and acceptance scripts

These scripts talk only to a running server over HTTP or to recorded files:

- `replay_llm.py`: serves recorded LLM outputs through a minimal OpenAI-compatible endpoint.
- `replay_session.py`: recreates a recorded session through the HTTP API and compares outputs.
- `acceptance/*.py`: earlier real-LLM acceptance protocols (blind continuity, burst HTTP smoke,
  forced Narrator rounds, internal ids). They were written against the original wire and are
  kept as protocol records; rerunning one needs owner authorization and its own preregistration.

The original in-process tooling (debug MCP server, playtest harness, plugin author/hub CLIs,
batteries and probes) imported the replaced `src/` backend and was removed with it; it remains
in history and has not been reconstructed yet.
