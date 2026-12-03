"""Actual S17 Historian prompt texts (summarizer.py 21..87) in the destination renderer.

Transcribed from segment17-result-01.json, SHA256
4d49149ef65936fa4c76b83b0c0d578db83cf2ff01c303ecb08f075c2a8fc8ed is the observer and the
result is sealed in segment17-seal-01.sha256: cases 1, 3a, 3b, 4, 5a and 6.
Declared divergences from the Source, all privacy closures:
- case 4: whisper and zone records reached the Historian; D drops every record with an audience.
- case 5a: the unknown author "C9" was printed as its internal ID; D raises instead.
The Source's `Player` label mapping has no D counterpart: history keeps stable authors.
No Source imports, execution, helpers or runtime paths are needed by tests.
"""

import pytest

from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.roles.historian.prompt.contracts import Event, Input
from backend_logic.roles.historian.prompt.run import run as render
from backend_logic.world.characters.contracts import ActorId

ANA, BRUNO, STRANGER = ActorId("C1"), ActorId("C2"), ActorId("C9")
REFERENCES = References(((ANA, "Ana"), (BRUNO, "Bruno")), (ANA, BRUNO))

SYSTEM = (
    "You are a Historian distilling the story so far, so it keeps fitting a\n"
    "smaller model's limited context window. You receive only public, observable\n"
    "events. Fold anything that still matters into the running world summary.\n"
    "\n"
    "FIELDS:\n"
    '- "story_summary": the FULL rewritten world summary; merge the current\n'
    "  summary with anything new from these events that matters going forward:\n"
    "  key facts, open promises or threats, relationships that changed, items\n"
    "  or people that appeared or disappeared. Prioritize not losing\n"
    "  information over brevity, but stay dense, not verbose.\n"
    "RULES:\n"
    "- These events are being discarded after this. If something matters\n"
    "  later in the public world, it must survive into story_summary.\n"
    "- TYPE=speech is an attributed claim, not automatically a canonical world fact.\n"
    "- TYPE=action is an attempt until a later TYPE=narration confirms its outcome.\n"
    "- Preserve uncertainty, unknown identities, unresolved threads, and attribution.\n"
    "  Never turn an unsupported claim or inference into an unqualified fact.\n"
    "- Never include private thoughts or inferred private mental state.\n"
)
HEADER = "EVENTS TO SUMMARIZE (oldest to newest, being discarded after this):\n"


def basic() -> tuple[Event, ...]:
    return (
        Event(1, ANA, "speech", "Hello there.", None),
        Event(1, BRUNO, "speech", "Welcome.", None),
        Event(2, "Narrator", "narration", "Rain falls.", None),
        Event(2, ANA, "thought", "SECRET-THOUGHT", None),
        Event(3, BRUNO, "action", "Bruno pours a drink.", None),
    )


def prompt(events: tuple[Event, ...], directives: str = "", summary: str = "") -> tuple[str, str]:
    rendered = render(Input(summary, directives, REFERENCES, events))
    return rendered.system, rendered.user


def test_actual_case_1_user_and_system_texts() -> None:
    system, user = prompt(basic())
    assert system == SYSTEM
    assert user == (
        "CURRENT STORY SUMMARY:\n"
        "  (none yet)\n"
        "\n" + HEADER + "  Turn 1 | TYPE=speech | SPEAKER=Ana: Hello there.\n"
        "  Turn 1 | TYPE=speech | SPEAKER=Bruno: Welcome.\n"
        "  Turn 2 | TYPE=narration | SPEAKER=Narrator: Rain falls.\n"
        "  Turn 3 | TYPE=action | SPEAKER=Bruno: Bruno pours a drink.\n"
    )
    assert "SECRET" not in user and "C1" not in user and "C2" not in user


def test_actual_case_3_directives_are_stripped_and_blank_ones_add_nothing() -> None:
    # Case 3a: "  Dark fantasy.  " -> block; case 3b: whitespace only -> unchanged prompt.
    stripped, _ = prompt((), "  Dark fantasy.  ")
    assert stripped == (
        SYSTEM + "\nWORLD DIRECTIVES (tone, rules, setting; always respect these):\nDark fantasy.\n"
    )
    blank, _ = prompt((), "   \n ")
    assert blank == SYSTEM


def test_actual_case_2_existing_summary_is_carried_verbatim() -> None:
    _, user = prompt((Event(1, ANA, "speech", "Hello.", None),), summary="The tavern is quiet.")
    assert user.startswith("CURRENT STORY SUMMARY:\n  The tavern is quiet.\n\n" + HEADER)


def test_actual_case_6_only_thoughts_leave_just_the_headers() -> None:
    events = (
        Event(1, ANA, "thought", "SECRET-A", None),
        Event(1, BRUNO, "thought", "SECRET-B", None),
    )
    _, user = prompt(events)
    assert user == "CURRENT STORY SUMMARY:\n  (none yet)\n\n" + HEADER


def test_divergence_case_4_records_with_any_audience_never_reach_the_historian() -> None:
    # The Source printed WHISPER-MARKER and ZONE-MARKER; D keeps only public history.
    events = (
        Event(1, BRUNO, "speech", "Welcome.", None),
        Event(2, BRUNO, "speech", "WHISPER-MARKER", (ANA,)),
        Event(2, BRUNO, "speech", "ZONE-MARKER", (ANA,)),
        Event(2, BRUNO, "action", "CLUSTER-MARKER", ()),
    )
    _, user = prompt(events)
    assert "MARKER" not in user
    assert user.endswith(HEADER + "  Turn 1 | TYPE=speech | SPEAKER=Bruno: Welcome.\n")


def test_divergence_case_5a_unknown_author_is_rejected_not_printed() -> None:
    events = (Event(1, STRANGER, "speech", "Who goes there?", None),)
    with pytest.raises(ValueError, match="Unknown canonical actor reference") as caught:
        prompt(events)
    assert "C9" not in str(caught.value)


def test_a_dropped_unknown_author_is_never_resolved() -> None:
    # Selection precedes labelling, so a private record of an unknown author is merely dropped.
    _, user = prompt((Event(1, STRANGER, "thought", "hidden", None),))
    assert user == "CURRENT STORY SUMMARY:\n  (none yet)\n\n" + HEADER
