"""Extract or replay a recorded call through the already-running owner backend.

`--extract-only` reads the session journal over the protected analysis endpoint and
performs no generation. `--execute` asks the app's replay route to dispatch through the
active provider binding it owns (real provider tokens); this process never reads
configuration, credentials or plugins.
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
import json
import os
import re
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass

from mcp.server.mcpserver.exceptions import ToolError
from mcp_server import DEFAULT_ROLEPLAY_URL, MAX_REPLAY_RUNS, DebugApiClient
from tool_evidence import read_json_file

from backend_logic.sessions.diagnostics.replay.hashing import payload_hash
from backend_logic.storage.files import JsonValue

REPOSITORY_DATA_DIR = Path(__file__).resolve().parents[1] / ".data"


@dataclass(frozen=True)
class Options:
    app_url: str
    session_id: str
    agent: str
    turn_number: int | None
    occurrence: int
    append_to_system: str
    replace_old: str
    replace_new: str
    runs: int
    max_tokens: int
    transport: str
    source_file: Path | None
    extract_only: bool
    request_timeout: float
    output: Path | None


def _runtime_data_roots() -> tuple[Path, ...]:
    configured = os.environ.get("ROLEPLAY_DATA_DIR")
    roots = [REPOSITORY_DATA_DIR.resolve()]
    if configured:
        roots.append(Path(os.path.abspath(configured)).resolve())
    return tuple(roots)


def _inside_runtime_data(path: Path) -> bool:
    target = path.resolve()
    return any(target == root or root in target.parents for root in _runtime_data_roots())


def _validate_output(output: Path | None) -> None:
    if output is None:
        return
    if _inside_runtime_data(output):
        raise ValueError("Evidence output must not target runtime data")
    if output.exists() or output.is_symlink():
        raise ValueError("Evidence output already exists; choose a fresh path")


def _write_evidence(output: Path, text: str) -> None:
    _validate_output(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive hard-link publication is atomic without overwriting a file that
    # appeared after preflight. Temporary evidence has owner-only permissions.
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=output.parent, delete=False
    ) as file:
        temporary = Path(file.name)
        try:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
            os.link(temporary, output)
        finally:
            temporary.unlink()


def recorded_source(source_file: Path) -> dict[str, JsonValue]:
    """Map an `--extract-only` export to the replay route's archived source body."""
    try:
        if _inside_runtime_data(source_file):
            raise ValueError("Use an exported archive outside runtime data")
        exported = read_json_file(source_file)
        record = exported.get("record") if isinstance(exported, dict) else None
        digest = exported.get("payload_sha256") if isinstance(exported, dict) else None
        if not isinstance(record, dict) or not isinstance(digest, str):
            raise ValueError("Invalid exported replay source file")
        session_id = record.get("session_id")
        agent = record.get("agent")
        turn_number = record.get("turn_number")
        request = record.get("request")
        if (
            not isinstance(session_id, str)
            or not isinstance(agent, str)
            or type(turn_number) is not int
            or not isinstance(request, dict)
        ):
            raise ValueError("Invalid exported replay source file")
    except OSError, ValueError:
        # Typed archive errors can echo supplied values; keep private evidence out of stderr.
        raise ValueError("Invalid exported replay source file") from None
    return {
        "session_id": session_id,
        "agent": agent,
        "turn_number": turn_number,
        "request": request,
        "payload_sha256": digest,
    }


def request_payload(options: Options) -> dict[str, JsonValue]:
    payload: dict[str, JsonValue] = {
        "agent": options.agent,
        "turn_number": options.turn_number,
        "occurrence": options.occurrence,
        "append_to_system": options.append_to_system,
        "replace_old": options.replace_old,
        "replace_new": options.replace_new,
        "runs": options.runs,
        "max_tokens": options.max_tokens,
        "transport": options.transport,
    }
    if options.source_file is not None:
        payload["recorded_source"] = recorded_source(options.source_file)
    return payload


def _parse_args(argv: Sequence[str] | None = None) -> Options:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-url", default=DEFAULT_ROLEPLAY_URL)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--agent", required=True)
    parser.add_argument("--turn-number", type=int)
    parser.add_argument("--occurrence", type=int, default=-1)
    parser.add_argument("--append-to-system", default="")
    parser.add_argument("--replace-old", default="")
    parser.add_argument("--replace-new", default="")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--max-tokens", type=int, default=0)
    parser.add_argument("--transport", choices=("http", "curl"), default="http")
    parser.add_argument(
        "--source-file", type=Path, help="Explicit trusted exported source for an audit session"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--extract-only", action="store_true", help="Read evidence; no generation")
    mode.add_argument(
        "--execute", action="store_true", help="Spend provider tokens; explicit consent required"
    )
    parser.add_argument("--request-timeout", type=float, default=420.0)
    parser.add_argument(
        "--output", type=Path, help="Write sanitized private evidence to a local file"
    )
    args = parser.parse_args(argv)
    options = Options(
        app_url=args.app_url,
        session_id=args.session_id,
        agent=args.agent,
        turn_number=args.turn_number,
        occurrence=args.occurrence,
        append_to_system=args.append_to_system,
        replace_old=args.replace_old,
        replace_new=args.replace_new,
        runs=args.runs,
        max_tokens=args.max_tokens,
        transport=args.transport,
        source_file=args.source_file,
        extract_only=args.extract_only,
        request_timeout=args.request_timeout,
        output=args.output,
    )
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", options.session_id):
        parser.error("session-id must contain only letters, digits, underscores or hyphens")
    if not 0 < options.request_timeout <= 1800:
        parser.error("request-timeout must be in (0, 1800]")
    if not 1 <= options.runs <= MAX_REPLAY_RUNS:
        parser.error(f"runs must be in 1..{MAX_REPLAY_RUNS}")
    if options.extract_only and (
        options.source_file
        or options.append_to_system
        or options.replace_old
        or options.replace_new
        or options.max_tokens
        or options.runs != 1
    ):
        parser.error("extract-only does not accept experimental edits/budgets/runs")
    try:
        _validate_output(options.output)
        if options.source_file is not None:
            recorded_source(options.source_file)
    except ValueError as error:
        parser.error(str(error))
    return options


async def run(options: Options, api: DebugApiClient | None = None) -> dict[str, JsonValue]:
    """Injection seam for offline tests; never loads live configuration or plugins.

    The remaining factor ranges (agent length, budgets, edit sizes, archive shape) are
    validated by the app's replay case, not duplicated here.
    """
    _validate_output(options.output)
    owned = api is None
    client = api or DebugApiClient(roleplay_url=options.app_url, timeout=options.request_timeout)
    try:
        if not options.extract_only:
            return await client.replay_call(options.session_id, request_payload(options))
        matches = await client.recorded_calls(
            options.session_id, options.agent, options.turn_number
        )
        if not matches:
            raise ToolError("No matching recorded LLM call")
        try:
            record = matches[options.occurrence]
        except IndexError:
            raise ToolError("Recorded call occurrence out of range") from None
        request = record.get("request")
        if not isinstance(request, dict) or not isinstance(request.get("body"), dict):
            raise ToolError("Recorded call has no production request body")
        # The same semantic hashes the replay route computes and verifies.
        return {
            "record": record,
            "payload_sha256": payload_hash(request.get("body")),
            "schema_sha256": payload_hash(request.get("response")),
        }
    finally:
        if owned:
            await client.aclose()


def main(argv: Sequence[str] | None = None) -> None:
    options = _parse_args(argv)
    try:
        result = asyncio.run(run(options))
    except (ToolError, ValueError) as error:
        raise SystemExit(str(error)) from None
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if options.output:
        _write_evidence(options.output, text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
