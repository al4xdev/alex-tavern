"""Render a recorded session as a readable screenplay-style markdown transcript.

The output is meant for narrative evaluation by a human reader or a clean-context
reviewer agent: it contains only what happened in the story (narration, dialogue,
actions, and clearly marked private thoughts), no code, config, prompts or routing IDs.

Usage:

    uv run python tools/render_transcript.py <run_dir_or_session_dir> [--out FILE]

Accepts either one playtest run directory (renders every session under `sessions/`) or
one `<root>/sessions/<id>/` directory containing `state.json`.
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

from tool_evidence import read_state, session_files

from backend_logic.sessions.state.contracts import SessionState
from backend_logic.world.characters.contracts import ActorId


async def load_state(session_dir: Path) -> SessionState:
    return await read_state(session_files(session_dir))


def _name(game: SessionState, actor: str) -> str:
    character = game.characters.get(ActorId(actor))
    # Historical authors always name a character or the Narrator; an unknown actor is
    # labelled generically rather than printing its routing ID.
    return character.mind.name if character is not None else "alguém"


def render_session(game: SessionState) -> str:
    """One markdown screenplay: turn-ordered narration, dialogue, and thoughts."""
    lines = [
        f"# Sessão {game.session_id}",
        "",
        f"Local: {game.scene.location}, {game.scene.time_of_day}",
        "Personagens: " + ", ".join(character.mind.name for character in game.characters.values()),
        "",
        "---",
        "",
    ]
    if game.story_summary:
        lines.extend(["*Resumo anterior:*", "", game.story_summary, ""])
    for item in game.history.inputs:
        if not item.records:
            continue
        lines.append(f"### Turno {item.turn_number}")
        for record in item.records:
            label = "Narrador" if record.speaker == "Narrator" else _name(game, record.speaker)
            whisper = ""
            if record.audience is not None:
                if record.audience:
                    hearers = ", ".join(_name(game, cid) for cid in record.audience)
                    verb = "percebe" if len(record.audience) == 1 else "percebem"
                    # Only an intentional whisper reads as "sussurrado"; a zone-computed
                    # audience is limited perception, not a confidence.
                    is_whisper = (
                        record.content_type == "speech" and record.audience_origin == "whisper"
                    )
                    kind = "sussurrado, " if is_whisper else ""
                    whisper = f" ({kind}só {hearers} {verb})"
                else:
                    whisper = " (ninguém além dele percebe)"
            if record.content_type == "narration":
                lines.append(f"*{record.content}*")
            elif record.content_type == "speech":
                lines.append(f"**{label}{whisper}:** {record.content}")
            elif record.content_type == "thought":
                lines.append(f"({label}, pensamento privado): {record.content}")
            else:
                lines.append(f"[{label}, ação{whisper}] {record.content}")
            lines.append("")
    return "\n".join(lines)


def _session_dirs(root: Path) -> list[Path]:
    if (root / "state.json").exists():
        return [root]
    sessions = root / "sessions"
    if sessions.is_dir():
        return sorted(path for path in sessions.iterdir() if (path / "state.json").exists())
    raise SystemExit(f"No state.json or sessions/ found under {root}")


async def render(root: Path) -> str:
    return "\n\n".join([render_session(await load_state(path)) for path in _session_dirs(root)])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Render recorded sessions as markdown.")
    parser.add_argument("root", type=Path, help="Playtest run directory or session directory")
    parser.add_argument("--out", type=Path, help="Write to this file instead of stdout")
    args = parser.parse_args(argv)
    root: Path = args.root
    out: Path | None = args.out
    rendered = asyncio.run(render(root))
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered + "\n", encoding="utf-8")
        print(f"Transcript written to {out}")
    else:
        print(rendered)


if __name__ == "__main__":
    main()
