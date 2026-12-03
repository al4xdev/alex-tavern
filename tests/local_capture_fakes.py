"""S7 slices using stable authors and D35 whole-input anchors, never Source imports.

Mixed Source puts different scenes on records in input4. D instead places the
single excluded historical-absence row in input3, with compacted boundary2. All
retained rows keep Source turn4/5. Other Source/D snapshot differences remain.
Constructed thought-audience and actor-narration rows are defensive diagnostics,
not a claim of producer reachability or a newly required schema combination.
"""

from copy import deepcopy
from typing import Literal

from physical_capture_fakes import PhysicalCase, physical_state

from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import HistoryRecord, InputHistory, InputRecord
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import FrontEvent, FrontState

type LocalCase = PhysicalCase | Literal["mixed-focused-B"]


def physical_case(case: LocalCase) -> PhysicalCase:
    return "forced-other" if case == "mixed-focused-B" else case


def local_state(case: LocalCase) -> SessionState:
    state = physical_state(physical_case(case))
    if case != "mixed-focused-B":
        return state
    fourth = state.history.inputs[0]
    before_absence = deepcopy(fourth.before)
    before_absence.scene.present_characters = [ActorId("C1")]
    before_absence.scene.positions.pop(ActorId("C2"), None)
    before_absence.front_state = FrontState(0, [], [], [], None)
    third = InputRecord(
        3,
        before_absence,
        None,
        [
            HistoryRecord(
                ActorId("C1"), "external public historically absent", "speech", False, None, "zone"
            ),
        ],
    )
    fourth.records.extend(
        (
            HistoryRecord(
                ActorId("C2"), "owned speech empty audience", "speech", False, [], "whisper"
            ),
            HistoryRecord(ActorId("C2"), "owned action", "action", False, [], "whisper"),
            HistoryRecord(ActorId("C2"), "owned thought", "thought", False, [], "whisper"),
            HistoryRecord(
                ActorId("C1"), "external public historically heard", "speech", False, None, "zone"
            ),
            HistoryRecord(ActorId("C1"), "external empty audience", "action", False, [], "whisper"),
            HistoryRecord(
                ActorId("C1"),
                "external directed heard",
                "action",
                False,
                [ActorId("C2")],
                "whisper",
            ),
            HistoryRecord(
                ActorId("C1"),
                "external directed elsewhere",
                "speech",
                False,
                [ActorId("C1")],
                "whisper",
            ),
            HistoryRecord(
                ActorId("C1"),
                "external thought directed",
                "thought",
                False,
                [ActorId("C2")],
                "whisper",
            ),
            HistoryRecord(
                ActorId("C1"), "legacy Player heard", "speech", False, [ActorId("C2")], "whisper"
            ),
            HistoryRecord(
                ActorId("C1"),
                "legacy Player private thought",
                "thought",
                False,
                [ActorId("C2")],
                "whisper",
            ),
            HistoryRecord("Narrator", "Narrator excluded", "narration", False, None, "zone"),
            HistoryRecord(
                ActorId("C2"), "owned other type excluded", "narration", False, None, "zone"
            ),
        )
    )
    state.history = InputHistory(2, [third, fourth])
    state.story_summary = "Synthetic public summary"
    state.narrator_directives = "Synthetic private direction"
    state.front_state.events.extend(
        (
            FrontEvent(
                "receivedDelivered",
                "frontA",
                ["frontB"],
                "observation",
                [],
                "Delivered cross-front fact",
                "Delivered fact",
                [ActorId("C1"), ActorId("C2")],
                ["frontB"],
                4,
            ),
            FrontEvent(
                "receivedSelected",
                "frontA",
                ["frontB"],
                "observation",
                [],
                "Undelivered cross-front fact",
                "Selected fact",
                [ActorId("C1")],
                [],
                4,
            ),
            FrontEvent(
                "ownedDelivered",
                "frontB",
                ["frontB"],
                "observation",
                [],
                "Owned delivered fact",
                "Owned delivered",
                [ActorId("C2")],
                ["frontB"],
                4,
            ),
            FrontEvent(
                "ownedUnaffected",
                "frontB",
                ["frontA"],
                "observation",
                [],
                "Owned without current affected membership",
                "Owned other audience",
                [],
                [],
                4,
            ),
            FrontEvent(
                "unrelated",
                "frontA",
                ["frontA"],
                "observation",
                [],
                "Unrelated fact",
                "Unrelated",
                [ActorId("C1")],
                [],
                4,
            ),
        )
    )
    state.history.validate()
    return state


def observed_owner(case: LocalCase) -> str | None:
    if case in ("no-front", "enriched-no-front"):
        return None
    return "frontA" if case in ("populated-control", "enriched-focused-A") else "frontB"


def observed_contents(case: LocalCase) -> tuple[str, ...]:
    if observed_owner(case) is None:
        return ()
    if case == "mixed-focused-B":
        return (
            "Synthetic prior speech",
            "owned speech empty audience",
            "owned action",
            "owned thought",
            "external public historically heard",
            "external directed heard",
            "legacy Player heard",
            "  synthetic hello  ",
        )
    if case == "skip-first":
        return ("Synthetic prior speech",)
    return ("Synthetic prior speech", "  synthetic hello  ")


def observed_events(case: LocalCase) -> tuple[tuple[str, ...], tuple[str, ...], frozenset[int]]:
    """Literal S7 selected IDs, event lines and final projected indexes."""
    if observed_owner(case) is None:
        return (), (), frozenset()
    if case == "mixed-focused-B":
        return (
            ("eventB", "receivedSelected"),
            (
                "  Turn 4 | LOCAL observation | Witnesses: Synthetic Bo | Synthetic bell noticed",
                "  Turn 4 | RECEIVED observation | Witnesses: Synthetic Ada, Synthetic Bo"
                " | Delivered cross-front fact",
                "  Turn 4 | RECEIVED observation | Witnesses: Synthetic Ada"
                " | Undelivered cross-front fact",
                "  Turn 4 | LOCAL observation | Witnesses: Synthetic Bo | Owned delivered fact",
                "  Turn 4 | LOCAL observation | Witnesses: (none)"
                " | Owned without current affected membership",
            ),
            frozenset((0, 2)),
        )
    if observed_owner(case) == "frontA":
        return (
            ("eventA", "eventSilent"),
            (
                "  Turn 4 | LOCAL observation | Witnesses: Synthetic Ada"
                " | Synthetic letter noticed",
                "  Turn 4 | LOCAL observation | Witnesses: Synthetic Ada"
                " | Synthetic unreferenced observation",
            ),
            frozenset((0, 1)),
        )
    return (
        ("eventB",),
        ("  Turn 4 | LOCAL observation | Witnesses: Synthetic Bo | Synthetic bell noticed",),
        frozenset((0,)),
    )
