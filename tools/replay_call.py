"""Extract or replay a recorded call through the already-running owner backend."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from mcp.server.fastmcp.exceptions import ToolError

from src.llm.replay import ReplayCallRequest, payload_hash
from src.paths import DATA_DIR
from src.pydantic_compat import dump
from tools.mcp_server import DEFAULT_ROLEPLAY_URL, DebugApiClient


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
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
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", args.session_id):
        parser.error("session-id must contain only letters, digits, underscores or hyphens")
    if not 0 < args.request_timeout <= 1800:
        parser.error("request-timeout must be in (0, 1800]")
    try:
        _validated_request(args)
        _validate_output(args.output)
    except ValueError as error:
        # Typed archive errors can echo supplied values; keep private evidence out of stderr.
        parser.error("Invalid exported replay source file" if args.source_file else str(error))
    if args.extract_only and (
        args.source_file
        or args.append_to_system
        or args.replace_old
        or args.replace_new
        or args.max_tokens
        or args.runs != 1
    ):
        parser.error("extract-only does not accept experimental edits/budgets/runs")
    return args


def _validate_output(output: Path | None) -> None:
    if output is None:
        return
    target = output.resolve()
    for root in (DATA_DIR.resolve(), (Path(__file__).resolve().parents[1] / ".data").resolve()):
        if target == root or root in target.parents:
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


def _request_payload(args: argparse.Namespace) -> dict[str, Any]:
    payload = {
        key: getattr(args, key)
        for key in (
            "agent",
            "turn_number",
            "occurrence",
            "append_to_system",
            "replace_old",
            "replace_new",
            "runs",
            "max_tokens",
            "transport",
        )
    }
    source_file = getattr(args, "source_file", None)
    if source_file is not None:
        try:
            target = source_file.resolve()
            roots = (DATA_DIR.resolve(), (Path(__file__).resolve().parents[1] / ".data").resolve())
            if any(target == root or root in target.parents for root in roots):
                raise ValueError("Use an exported archive outside runtime data")
            exported = json.loads(source_file.read_text(encoding="utf-8"))
            record = exported["record"]
            source = {
                key: record[key]
                for key in ("session_id", "agent", "turn_number", "provider", "model")
            }
            source["payload_sha256"] = exported["payload_sha256"]
            source["request"] = {
                key: record["request"][key]
                for key in (
                    "payload",
                    "messages",
                    "max_tokens",
                    "response_format",
                    "provider_options",
                )
            }
            source["request"]["provider_options"] = {
                key: record["request"]["provider_options"][key]
                for key in ("api_base", "thinking_enabled", "output_budget_supported")
            }
        except (OSError, ValueError, KeyError, TypeError):
            raise ValueError("Invalid exported replay source file") from None
        payload["recorded_source"] = source
    return payload


def _validated_request(args: argparse.Namespace) -> ReplayCallRequest:
    try:
        return ReplayCallRequest(**_request_payload(args))
    except ValueError:
        if getattr(args, "source_file", None) is not None:
            raise ValueError("Invalid exported replay source file") from None
        raise


async def run(args: argparse.Namespace, api: DebugApiClient | None = None) -> dict[str, Any]:
    """Injection seam for offline tests; never load live configuration/plugins."""
    _validate_output(args.output)
    request = _validated_request(args)
    owned = api is None
    api = api or DebugApiClient(roleplay_url=args.app_url, timeout=args.request_timeout)
    try:
        if not args.extract_only:
            return await api.replay_call(args.session_id, dump(request))
        records = await api.debug_log(args.session_id, 1000)
        if len(records) >= 1000:
            raise ToolError(
                "Source may be truncated at 1000 records; use a bounded experimental session"
            )
        matches = [
            r
            for r in records
            if r.get("agent") == request.agent
            and (request.turn_number is None or r.get("turn_number") == request.turn_number)
            and isinstance(r.get("request"), dict)
        ]
        if not matches:
            raise ToolError("No matching recorded LLM call")
        try:
            record = matches[request.occurrence]
        except IndexError:
            raise ToolError("Recorded call occurrence out of range") from None
        payload = record["request"].get("payload")
        if not isinstance(payload, dict):
            raise ToolError("Recorded call has no production payload")
        return {
            "record": record,
            "payload_sha256": payload_hash(payload),
            "schema_sha256": payload_hash(
                {
                    "response_format": record["request"].get("response_format"),
                    "native_format": payload.get("text", {}).get("format"),
                }
            ),
        }
    finally:
        if owned:
            await api.aclose()


def main(argv: Sequence[str] | None = None) -> None:
    args = _parse_args(argv)
    try:
        result = asyncio.run(run(args))
    except (ToolError, ValueError) as error:
        raise SystemExit(str(error)) from None
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        _write_evidence(args.output, text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
