"""A viewer WITHOUT an identity ledger, as in the suggest prompt for a never-ensured actor.

Oracle: ref agents/perspective.py viewer_speaker_label (388-392: no ledger -> canonical
name), project_text_for_viewer (416-436: no ledger -> only IDs replaced, others become
'an unfamiliar person') and agents/character.py:469 (history content is not rewritten).
The parity scenario's suggest call: Thorn's own speech "Lyra, ..." keeps Lyra's name.
"""

from pathlib import Path

import pytest
from test_character_queue_and_suggestions import _snap
from test_compaction_restore import Harness
from test_director_beat import _make_state

from backend_logic.roles.character.context.history import run as history
from backend_logic.roles.character.context.history.contracts import Input as HistoryInput
from backend_logic.roles.suggest.moves.pipeline import build_suggestion_context
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.history import HistoryRecord, InputHistory, InputRecord
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.characters.identity.text import run as projecting
from backend_logic.world.characters.identity.text.contracts import Input as TextInput
from backend_logic.world.characters.perspective import PersonView
from backend_logic.world.scene.contracts import Scene

THORN, LYRA = ActorId("C1"), ActorId("C2")
NAMES = {THORN: "Thorn", LYRA: "Lyra"}


def test_unledgered_text_replaces_only_actor_ids() -> None:
    text = "C2 waits by the door; Lyra hums; C1 listens."
    projected = projecting.run(TextInput(text, NAMES, {}, THORN, "unledgered"))
    assert projected == "an unfamiliar person waits by the door; Lyra hums; Thorn listens."
    with pytest.raises(ValueError, match="Unledgered projection cannot receive"):
        projecting.run(
            TextInput(text, NAMES, {LYRA: PersonView(None, "x", 0)}, THORN, "unledgered")
        )


def _history(tmp_path: Path) -> InputHistory:
    state = _make_state(Harness(tmp_path))
    return InputHistory(
        0,
        [
            InputRecord(
                1,
                _snap(state),
                None,
                [
                    HistoryRecord(
                        THORN,
                        "Lyra, that medallion is humming again.",
                        "speech",
                        False,
                        None,
                        "zone",
                    ),
                    HistoryRecord(
                        LYRA, "It is resonating, Thorn. Ask C2.", "speech", False, None, "zone"
                    ),
                ],
            )
        ],
    )


def test_history_without_a_ledger_keeps_canonical_speakers_and_content(tmp_path: Path) -> None:
    rows = _history(tmp_path)
    text = history.run(HistoryInput(rows, THORN, NAMES, None, None, TokenCount(1024)))
    assert text == (
        "Turn 1 | TYPE=SPEECH | SPEAKER=Thorn: Lyra, that medallion is humming again.\n"
        # IDs still never reach the prompt: Thorn has no ledger entry for C2.
        "Turn 1 | TYPE=SPEECH | SPEAKER=Lyra: It is resonating, Thorn. Ask an unfamiliar person."
    )
    # An existing (even empty) ledger is different: unknown people stay anonymous.
    ledgered = history.run(HistoryInput(rows, THORN, NAMES, {}, None, TokenCount(1024)))
    assert "SPEAKER=an unfamiliar person" in ledgered
    assert "Lyra" not in ledgered


def test_suggestion_context_without_a_ledger_matches_the_source() -> None:
    characters = {
        THORN: Character(Mind("Thorn", "", [], "calm"), Body("Thorn", "", "")),
        LYRA: Character(Mind("Lyra", "", [], "calm"), Body("Lyra", "", "")),
    }
    scene = Scene("Tavern", "night", [THORN, LYRA, "Player"], {}, {}, {})
    context = build_suggestion_context(scene, characters, THORN, "Lyra guards C2's relic.", None)
    assert context == (
        "Current setting: Tavern | night\n"
        "WORLD RULES (tone and setting):\n"
        "Lyra guards an unfamiliar person's relic."
    )
