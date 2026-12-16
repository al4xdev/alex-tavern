"""Run a controlled repeated-prefix probe through Alex Tavern's provider path.

The probe opens the application runtime over an explicit data root (its stored
configuration, provider registry, shared client and evidence journal) and sends one warm
request, N identical repeats and an early-prefix negative control through the same
configured model call every role uses. The ACTIVE provider must be the requested one;
the probe never switches it. Credentials are neither printed nor logged; complete calls
remain in `<data root>/sessions/cache-probe-<provider>-<nonce>/debug.jsonl`.
"""

from __future__ import annotations

# ruff: noqa: E402
import sys
from pathlib import Path

# Run as `python tools/<name>.py`: sibling tool modules are importable from the script
# directory; the repository root is added for the application packages.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
import asyncio
import hashlib
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

import httpx
from tool_evidence import (
    SessionFiles,
    admit_json,
    agent_of,
    field_int,
    field_number,
    field_object,
    is_terminal_attempt,
    read_journal,
)

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.evidence.journal.contracts import JournalLine
from backend_logic.llm.evidence.journal.sink import JournalFactory
from backend_logic.llm.request.contracts import Message, PromptMessage, Text
from backend_logic.runtime.application.capture.run import run as capture_binding
from backend_logic.runtime.application.contracts import Input as AppInput
from backend_logic.runtime.application.run import run as open_runtime
from backend_logic.runtime.bootstrap.experience.contracts import ExperienceId, Failure
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.run import run as call_model
from backend_logic.runtime.paths import RuntimePaths
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue

REPOSITORY = Path(__file__).resolve().parents[1]


class ProbeError(RuntimeError):
    """The probe cannot run against this runtime as requested."""


class _NoExperienceInstaller:
    """The probe never installs or activates Experiences; a fresh root defers bootstrap."""

    def sync_hub(self, *, force: bool) -> None:
        del force
        raise ProbeError("The cache probe does not bootstrap Experiences")

    def activate(self, experience_id: ExperienceId) -> None:
        del experience_id
        raise ProbeError("The cache probe does not bootstrap Experiences")

    def rebuild_environment(self) -> None:
        raise ProbeError("The cache probe does not bootstrap Experiences")


class _SilentReporter:
    def deferred(self, failure: Failure, *, cause: Exception) -> None:
        del failure, cause


def build_probe_messages(probe_nonce: str, *, negative: bool = False) -> tuple[PromptMessage, ...]:
    """Build a long unique prefix; the negative variant changes token zero."""
    marker = "NEGATIVE early-prefix variant" if negative else "CONTROL repeated-prefix variant"
    stable_lines = [
        f"Alex Tavern cache probe {probe_nonce} immutable reference line {index:03d}."
        for index in range(128)
    ]
    return (
        Message("system", f"{marker}.\n" + "\n".join(stable_lines)),
        Message("user", "Reply with only the word OK."),
    )


def _prompt_sha256(messages: tuple[PromptMessage, ...]) -> str:
    serialized = json.dumps(
        [
            {"role": message.role, "content": message.content}
            for message in messages
            if isinstance(message, Message)
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode()).hexdigest()


def summarize_probe(
    entries: list[JournalLine],
    *,
    provider: str,
    model: str,
    api_base: str,
    session_id: str,
    prompt_sha256: str,
    server_info: JsonValue = None,
) -> dict[str, JsonValue]:
    """Create a secret-free evidence object from the probe's journal lines."""
    calls: list[dict[str, JsonValue]] = []
    for entry in entries:
        agent = agent_of(entry)
        if not agent.startswith("prompt_cache_probe:") or not is_terminal_attempt(entry):
            continue
        response = field_object(entry, "response") or {}
        elapsed = field_number(response, "elapsed_seconds")
        calls.append(
            {
                "phase": agent.removeprefix("prompt_cache_probe:"),
                "duration_ms": round(elapsed * 1000, 3) if elapsed is not None else None,
                "usage": response.get("usage"),
                "prompt_cache": {
                    "hit_tokens": response.get("cache_hit_tokens"),
                    "miss_tokens": response.get("cache_miss_tokens"),
                },
                "error": response.get("failure_kind") if response else "not_dispatched",
            }
        )

    def hits(selected: Callable[[str], bool]) -> list[int]:
        found: list[int] = []
        for call in calls:
            cache = call["prompt_cache"]
            hit = field_int(cache, "hit_tokens") if isinstance(cache, dict) else None
            if selected(str(call["phase"])) and hit is not None:
                found.append(hit)
        return found

    repeated_hits = hits(lambda phase: phase.startswith("repeat-"))
    negative_hits = hits(lambda phase: phase == "negative")
    best_repeated_hit = max(repeated_hits, default=0)
    negative_hit = max(negative_hits, default=0)
    positive_verified = best_repeated_hit > 0
    negative_verified = bool(negative_hits) and negative_hit < best_repeated_hit
    calls_document: list[JsonValue] = list(calls)
    return {
        "captured_at": datetime.now(UTC).isoformat(),
        "provider": provider,
        "model": model,
        "api_base": api_base,
        "session_id": session_id,
        "prompt_sha256": prompt_sha256,
        "server": server_info,
        "calls": calls_document,
        "best_repeated_hit_tokens": best_repeated_hit,
        "negative_hit_tokens": negative_hit,
        "positive_probe_verified": positive_verified,
        "negative_probe_verified": negative_verified,
        "verified": positive_verified and negative_verified,
    }


async def _llama_props(client: httpx.AsyncClient, api_base: str, timeout: float) -> JsonValue:
    api_root = api_base.rstrip("/").removesuffix("/v1")
    response = await client.get(api_root + "/props", timeout=httpx.Timeout(timeout))
    response.raise_for_status()
    props = admit_json(response.json())
    if not isinstance(props, dict):
        return None
    defaults = props.get("default_generation_settings")
    model_alias = props.get("model_alias")
    return {
        "build_info": props.get("build_info"),
        "model_alias": Path(model_alias).name if isinstance(model_alias, str) else None,
        "model_ftype": props.get("model_ftype"),
        "context_tokens": defaults.get("n_ctx") if isinstance(defaults, dict) else None,
        "total_slots": props.get("total_slots"),
        "endpoint_metrics": props.get("endpoint_metrics"),
        "endpoint_slots": props.get("endpoint_slots"),
    }


async def run_probe(
    provider: str,
    data_root: Path,
    repeats: int,
    settle_seconds: float,
    *,
    client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
) -> dict[str, JsonValue]:
    """Call the active provider through the configured model call and its journal."""
    nonce = uuid4().hex
    messages = build_probe_messages(nonce)
    session_id = SessionId(f"cache-probe-{provider}-{nonce[:8]}")
    paths = RuntimePaths(data_root=data_root, assets_root=REPOSITORY / "backend_logic" / "assets")
    async with open_runtime(
        AppInput(paths=paths),
        installer=_NoExperienceInstaller(),
        reporter=_SilentReporter(),
        now=lambda: datetime.now(UTC),
        evidence=JournalFactory(recorded_at=lambda: datetime.now(UTC).isoformat()),
        client_factory=client_factory,
    ) as runtime:
        binding = capture_binding(runtime)
        active = binding.defaults.provider
        if active.name != provider:
            raise ProbeError(
                f"Active provider is {active.name!r}, not {provider!r}; the probe never switches it"
            )
        settings = active.settings
        server_info: JsonValue = None
        if provider == "llama_cpp":
            server_info = await _llama_props(
                binding.client, settings.api_base, float(settings.llm_timeout_seconds)
            )

        async def probe(agent: str, prompt: tuple[PromptMessage, ...]) -> None:
            await call_model(
                ModelInput(
                    Fresh(prompt, Text(), TokenCount(8)),
                    Observation(session_id, 0, f"prompt_cache_probe:{agent}", "", None),
                    retries=0,
                ),
                binding=binding,
            )

        async def settle() -> None:
            if settle_seconds:
                await asyncio.sleep(settle_seconds)

        await probe("warm", messages)
        for index in range(1, repeats + 1):
            await settle()
            await probe(f"repeat-{index}", messages)
        await settle()
        await probe("negative", build_probe_messages(nonce, negative=True))
        model, api_base = settings.model, settings.api_base

    entries = await read_journal(SessionFiles(data_root, session_id))
    return summarize_probe(
        entries,
        provider=provider,
        model=model,
        api_base=api_base,
        session_id=session_id,
        prompt_sha256=_prompt_sha256(messages),
        server_info=server_info,
    )


def _default_data_root() -> Path:
    # The application's own resolution: ROLEPLAY_DATA_DIR, else `.data` in the CWD.
    return Path(os.path.abspath(os.environ.get("ROLEPLAY_DATA_DIR") or ".data"))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("deepseek", "llama_cpp"), required=True)
    parser.add_argument("--data-root", type=Path, default=None)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument(
        "--settle-seconds",
        type=float,
        default=None,
        help="Delay between calls; defaults to 2s for DeepSeek and 0s for llama.cpp.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    repeats: int = args.repeats
    provider: str = args.provider
    if repeats < 1:
        raise SystemExit("--repeats must be at least 1")
    requested: float | None = args.settle_seconds
    settle_seconds = (
        requested if requested is not None else (2.0 if provider == "deepseek" else 0.0)
    )
    if settle_seconds < 0:
        raise SystemExit("--settle-seconds cannot be negative")
    data_root: Path = (args.data_root or _default_data_root()).resolve()
    try:
        result = asyncio.run(run_probe(provider, data_root, repeats, settle_seconds))
    except ProbeError as error:
        raise SystemExit(str(error)) from None
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["verified"] is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
