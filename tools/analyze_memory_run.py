"""Localize where a memory marker is lost in a recorded playtest run.

Given a playtest run directory and one or more deterministic markers (for example
`ORQUÍDEA-741`), this tool answers, layer by layer, where each marker survives:

1. STATE      the persisted session history, and as which content_type/speaker;
2. SELECTION  the Character role's own history projection (`roles.character.context.
              history`), recomputed offline for each character from its own ledger;
3. PROMPT     the effective messages of each real character request (journal);
4. RESPONSE   the accepted content of each character response (journal).

A marker absent from a layer while present in the previous one pinpoints the losing
layer. Usage:

    uv run python tools/analyze_memory_run.py <run_dir> \
        --marker "ORQUÍDEA-741" --marker "GIRASSOL-222" \
        --context-max 65536 --max-tokens-character 512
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
import re

from tool_evidence import (
    agent_of,
    is_dispatched,
    prompt_text,
    read_journal,
    read_state,
    session_files,
    successful_content,
)

from backend_logic.llm.evidence.journal.contracts import JournalLine
from backend_logic.roles.character.context.history.contracts import Input as HistoryInput
from backend_logic.roles.character.context.history.run import run as character_history
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.storage.files import JsonValue

LAYERS = ("state", "selection", "prompt", "response")


def analyze_state_layer(game: SessionState, marker: str) -> list[JsonValue]:
    """Layer 1: marker occurrences in the persisted history (undo suffix)."""
    return [
        {
            "turn_number": item.turn_number,
            "speaker": record.speaker,
            "content_type": record.content_type,
        }
        for item in game.history.inputs
        for record in item.records
        if re.search(marker, record.content)
    ]


def analyze_selection_layer(
    game: SessionState, marker: str, context_max: int, max_tokens_character: int
) -> dict[str, JsonValue]:
    """Layer 2: recompute each character's history projection offline."""
    names = {cid: character.mind.name for cid, character in game.characters.items()}
    selection: dict[str, JsonValue] = {}
    for character_id in game.characters:
        perspective = game.character_perspectives.get(character_id)
        text = character_history(
            HistoryInput(
                game.history,
                character_id,
                names,
                # No ledger is distinct from an empty one, as in the Character role.
                perspective.people if perspective is not None else None,
                TokenCount(context_max),
                TokenCount(max_tokens_character),
            )
        )
        selection[character_id] = bool(re.search(marker, text))
    return selection


def _character_calls(records: list[JournalLine]) -> list[JournalLine]:
    return [
        line for line in records if agent_of(line).startswith("character:") and is_dispatched(line)
    ]


def analyze_prompt_layer(records: list[JournalLine], marker: str) -> list[JsonValue]:
    """Layer 3: marker presence in each real character LLM request."""
    return [
        {
            "turn_number": line.get("turn_number"),
            "agent": agent_of(line),
            "present": bool(re.search(marker, prompt_text(line))),
        }
        for line in _character_calls(records)
    ]


def analyze_response_layer(records: list[JournalLine], marker: str) -> list[JsonValue]:
    """Layer 4: marker presence in each accepted character LLM response."""
    rows: list[JsonValue] = []
    for line in _character_calls(records):
        content = successful_content(line)
        rows.append(
            {
                "turn_number": line.get("turn_number"),
                "agent": agent_of(line),
                "present": content is not None and bool(re.search(marker, content)),
            }
        )
    return rows


def _rows(value: JsonValue) -> list[dict[str, JsonValue]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def localize_loss(analysis: dict[str, JsonValue]) -> str:
    """Name the first layer where the marker disappears."""
    state_rows = _rows(analysis["state"])
    if not state_rows:
        return "CAMADA 1 (estado): o marcador nunca foi persistido no histórico"
    if not any(row.get("content_type") in ("speech", "action") for row in state_rows):
        return (
            "CAMADA 2 (seleção): o marcador existe no estado mas nunca como speech/action; "
            "o filtro de content_type o esconde de todos os personagens"
        )
    selection = analysis["selection"]
    if not isinstance(selection, dict) or not any(value is True for value in selection.values()):
        return "CAMADA 2 (seleção): filtro/orçamento removeu o marcador do contexto recomputado"
    if not any(row.get("present") is True for row in _rows(analysis["prompt"])):
        return "CAMADA 3 (prompt): o marcador não chegou a nenhuma request de personagem"
    if not any(row.get("present") is True for row in _rows(analysis["response"])):
        return (
            "CAMADA 4 (provider/modelo): o marcador estava no prompt mas nunca "
            "apareceu em uma resposta"
        )
    return "sem perda: o marcador sobreviveu às quatro camadas"


def analyze_marker(
    game: SessionState,
    records: list[JournalLine],
    marker: str,
    context_max: int,
    max_tokens_character: int,
) -> dict[str, JsonValue]:
    analysis: dict[str, JsonValue] = {
        "marker": marker,
        "state": analyze_state_layer(game, marker),
        "selection": analyze_selection_layer(game, marker, context_max, max_tokens_character),
        "prompt": analyze_prompt_layer(records, marker),
        "response": analyze_response_layer(records, marker),
    }
    analysis["localization"] = localize_loss(analysis)
    return analysis


def render_text(session_id: str, analyses: list[dict[str, JsonValue]]) -> str:
    lines = [f"Sessão {session_id}"]
    for analysis in analyses:
        lines.append(f"\n## Marcador: {analysis['marker']}")
        state_rows = _rows(analysis["state"])
        if state_rows:
            occurrences = ", ".join(
                f"turno {row['turn_number']} ({row['speaker']}/{row['content_type']})"
                for row in state_rows
            )
            lines.append(f"1. ESTADO    : presente: {occurrences}")
        else:
            lines.append("1. ESTADO    : AUSENTE do histórico persistido")
        selection = analysis["selection"]
        lines.append(
            "2. SELEÇÃO   : "
            + ", ".join(
                f"{cid}={'ok' if present is True else 'PERDIDO'}"
                for cid, present in (selection.items() if isinstance(selection, dict) else [])
            )
        )
        prompt_by_agent: dict[str, list[str]] = {}
        for row in _rows(analysis["prompt"]):
            if row.get("present") is True:
                prompt_by_agent.setdefault(str(row["agent"]), []).append(str(row["turn_number"]))
        lines.append(
            "3. PROMPT    : "
            + (
                "; ".join(
                    f"{agent} nos turnos [{', '.join(turns)}]"
                    for agent, turns in prompt_by_agent.items()
                )
                or "AUSENTE de todas as requests de personagem"
            )
        )
        response_hits = [row for row in _rows(analysis["response"]) if row.get("present") is True]
        lines.append(
            "4. RESPOSTA  : "
            + (
                "; ".join(f"{row['agent']} no turno {row['turn_number']}" for row in response_hits)
                or "AUSENTE de todas as respostas de personagem"
            )
        )
        lines.append(f"=> {analysis['localization']}")
    return "\n".join(lines)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Localize where memory markers are lost.")
    parser.add_argument("run_dir", type=Path, help="Playtest run directory (contains sessions/)")
    parser.add_argument("--marker", action="append", required=True, dest="markers")
    parser.add_argument("--context-max", type=int, default=65536)
    parser.add_argument("--max-tokens-character", type=int, default=512)
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    return parser.parse_args(argv)


async def analyze_run(
    run_dir: Path, markers: list[str], context_max: int, max_tokens_character: int
) -> list[tuple[str, list[dict[str, JsonValue]]]]:
    sessions_root = run_dir / "sessions"
    session_dirs = sorted(path for path in sessions_root.iterdir() if path.is_dir())
    if not session_dirs:
        raise SystemExit(f"No sessions found under {sessions_root}")
    results: list[tuple[str, list[dict[str, JsonValue]]]] = []
    for session_dir in session_dirs:
        files = session_files(session_dir)
        game = await read_state(files)
        records = await read_journal(files)
        results.append(
            (
                session_dir.name,
                [
                    analyze_marker(game, records, marker, context_max, max_tokens_character)
                    for marker in markers
                ],
            )
        )
    return results


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    markers: list[str] = args.markers
    results = asyncio.run(
        analyze_run(args.run_dir, markers, args.context_max, args.max_tokens_character)
    )
    as_json: bool = args.json
    if as_json:
        output: list[JsonValue] = [
            {"session_id": session_id, "markers": list[JsonValue](analyses)}
            for session_id, analyses in results
        ]
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return
    for session_id, analyses in results:
        print(render_text(session_id, analyses))
        print()


if __name__ == "__main__":
    main()
