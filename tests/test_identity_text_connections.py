"""Real lexical runs, with expectations from perspective396–437 and reader_state58–77.

Literal replacement, punctuation-bearing name boundaries and remaining-ID rejection
intentionally correct source behavior; these checks do not establish content
visibility or recognition of undeclared IDs.
"""

from copy import deepcopy
from typing import Literal

import pytest

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.identity.text.contracts import Input
from backend_logic.world.characters.identity.text.pipeline import Pipe
from backend_logic.world.characters.identity.text.run import run
from backend_logic.world.characters.perspective import PersonView


@pytest.mark.parametrize(
    "mode,known,expected",
    [
        ("prose", "Lyra", "Lyra meets Lyra near Ada"),
        ("label", "Lyra", "Bea meets Lyra near Ada"),
        ("prose", None, "traveler meets traveler near Ada"),
        ("label", None, "Bea meets traveler near Ada"),
        ("prose", "Bea", "Bea meets Bea near Ada"),
        ("label", "Bea", "Bea meets Bea near Ada"),
        ("prose", "", "traveler meets traveler near Ada"),
        ("label", "", "Bea meets traveler near Ada"),
    ],
)
def test_modes_preserve_reader_prose_and_label_variants(
    mode: Literal["prose", "label"], known: str | None, expected: str
) -> None:
    a, b = ActorId("C1"), ActorId("C2")
    initial = Input(
        "Bea meets C2 near C1", {a: "Ada", b: "Bea"}, {b: PersonView(known, "traveler", 4)}, a, mode
    )
    unchanged = deepcopy(initial)
    assert run(initial) == expected
    assert initial == unchanged


@pytest.mark.parametrize(
    "mode,prepared_name,prepared_reference",
    [("prose", None, "Lyra"), ("label", "Lyra", "traveler")],
)
def test_prepare_detaches_person_views_without_changing_order_or_source_turn(
    mode: Literal["prose", "label"],
    prepared_name: str | None,
    prepared_reference: str,
) -> None:
    a, b, c = ActorId("C1"), ActorId("C2"), ActorId("C3")
    people = {c: PersonView("Lyra", "traveler", 9), b: PersonView(None, "guard", 3)}
    names = {a: "Ada", b: "Bea", c: "Cy"}
    initial = Input("C3", names, people, a, mode)
    unchanged = deepcopy(initial)
    pipe = Pipe.get(initial).prepare_view()
    copied = pipe.container.people
    assert copied is not None and copied is not people
    assert list(copied) == [c, b]
    assert copied[c] == PersonView(prepared_name, prepared_reference, 9)
    assert copied[b].source_turn == 3
    assert all(copied[actor] is not people[actor] for actor in people)
    copied[c].reference = "local change"
    assert initial == unchanged and pipe.container.projected == "C3"
    assert not pipe.container.confirmed


@pytest.mark.parametrize(
    "mode,reverse,expected",
    [
        ("prose", False, "guard / guard / guard"),
        ("prose", True, "Cy / Cy / guard"),
        ("label", False, "Cy / Bea / Cy"),
        ("label", True, "Cy / Bea / Cy"),
    ],
)
def test_alias_collision_retains_sequential_people_passes(
    mode: Literal["prose", "label"], reverse: bool, expected: str
) -> None:
    a, b, c = ActorId("C1"), ActorId("C2"), ActorId("C3")
    # C2's unknown reference collides with C3's canonical name. A single-pass
    # replacement would incorrectly erase the insertion-order distinction here.
    people = {b: PersonView(None, "Cy", 1), c: PersonView(None, "guard", 2)}
    if reverse:
        people = dict(reversed(people.items()))
    initial = Input("C2 / Bea / Cy", {a: "Ada", b: "Bea", c: "Cy"}, people, a, mode)
    assert run(initial) == expected


def test_label_does_not_redact_another_actors_canonical_name_used_as_believed_alias() -> None:
    a, b, c = ActorId("C1"), ActorId("C2"), ActorId("C3")
    people = {b: PersonView("Cy", "traveler", 1), c: PersonView(None, "guard", 2)}
    names = {a: "Ada", b: "Bea", c: "Cy"}
    assert run(Input("Cy / C2", names, people, a, "label")) == "Cy / Cy"
    assert run(Input("Cy / C2", names, people, a, "prose")) == "guard / guard"


def test_label_uncovered_ids_do_not_disclose_names_or_process_foreign_people() -> None:
    a, b, outsider = ActorId("C1"), ActorId("C2"), ActorId("C999")
    initial = Input(
        "C1 C2 Bea C999 C777",
        {a: "Ada", b: "Bea"},
        {outsider: PersonView(None, "foreign reference", 1)},
        a,
        "label",
    )
    unchanged = deepcopy(initial)
    assert run(initial) == "Ada an unfamiliar person Bea C999 C777"
    assert initial == unchanged


def test_word_boundaries_and_case_differ_for_ids_and_canonical_names() -> None:
    a, b = ActorId("C1"), ActorId("C2")
    initial = Input(
        "C2 c2 XC2 C2X C2_ C2's (C2) éC2 C2é Bea bEA Beatrice Bea_ Bea's Bea-é",
        {a: "Ada", b: "Bea"},
        {b: PersonView(None, "traveler", 1)},
        a,
        "prose",
    )
    assert run(initial) == (
        "traveler c2 XC2 C2X C2_ traveler's (traveler) éC2 C2é "
        "traveler traveler Beatrice Bea_ traveler's traveler-é"
    )


def test_complete_prose_ignores_extra_people_without_requiring_a_view_of_self() -> None:
    a, b, outsider = ActorId("C1"), ActorId("C2"), ActorId("C999")
    initial = Input(
        "C999 Bea C1",
        {a: "Ada", b: "Bea"},
        {b: PersonView("Lyra", "traveler", 1), outsider: PersonView(None, "outsider", 0)},
        a,
        "prose",
    )
    unchanged = deepcopy(initial)
    assert run(initial) == "C999 Lyra Ada"
    assert initial == unchanged


@pytest.mark.parametrize(
    "name,text,expected",
    [
        ("Dr.", "DR. Dr.x éDr. Dr._ Dr.é", "traveler Dr.x éDr. Dr._ Dr.é"),
        ("(Fox)", "(FOX) x(Fox) (Fox)x é(Fox) (Fox)é", "traveler x(Fox) (Fox)x é(Fox) (Fox)é"),
        (".Fox", ".FOX and x.Fox then (.Fox)", "traveler and x.Fox then (traveler)"),
        ("+", "+ a+ +b (+)", "traveler a+ +b (traveler)"),
    ],
)
def test_punctuation_name_boundaries_reject_adjacent_unicode_word_characters(
    name: str, text: str, expected: str
) -> None:
    a, b = ActorId("C1"), ActorId("C2")
    assert (
        run(Input(text, {a: "Ada", b: name}, {b: PersonView(None, "traveler", 1)}, a, "prose"))
        == expected
    )


def test_unicode_apostrophes_and_regex_punctuation_are_escaped_literally() -> None:
    a, b, c = ActorId("C1"), ActorId("actor.+id"), ActorId("C3")
    initial = Input(
        "(actor.+id), Ari.+Z; actorXXid AriXXZ D'ÁVILA C3\nC1!",
        {a: "Zoë", b: "Ari.+Z", c: "D'Ávila"},
        {b: PersonView(None, "l'étrangère", 2), c: PersonView(None, "viajante", 3)},
        a,
        "prose",
    )
    assert run(initial) == "(l'étrangère), l'étrangère; actorXXid AriXXZ viajante viajante\nZoë!"


@pytest.mark.parametrize("mode", ["prose", "label"])
def test_replacement_values_never_interpret_backslashes_as_regex_references(
    mode: Literal["prose", "label"],
) -> None:
    a, b, c = ActorId("C1"), ActorId("C2"), ActorId("C3")
    alias, reference, own = r"Lyra\1\g<name>", r"traveler\q\n", r"Ada\2\g<0>"
    initial = Input(
        "C1 / C2 / C3 / Bea / Cy",
        {a: own, b: "Bea", c: "Cy"},
        {b: PersonView(alias, "unused", 1), c: PersonView(None, reference, 2)},
        a,
        mode,
    )
    final_bea = alias if mode == "prose" else "Bea"
    final_cy = "Cy" if mode == "label" else reference
    assert run(initial) == f"{own} / {alias} / {reference} / {final_bea} / {final_cy}"


def test_lexical_projection_is_not_a_visibility_filter() -> None:
    a, b = ActorId("C1"), ActorId("C2")
    # Only the caller can know whether this content is authorized. Text accepts
    # already-filtered content and does not invent an audience or erase facts.
    initial = Input(
        "Bea hides a key",
        {a: "Ada", b: "Bea"},
        {b: PersonView(None, "traveler", 1)},
        a,
        "prose",
    )
    assert run(initial) == "traveler hides a key"


@pytest.mark.parametrize("text", ["", "Bea hides a key", "C1"])
def test_prose_rejects_missing_person_view_before_preparation(text: str) -> None:
    a, b, c, outsider = ActorId("C1"), ActorId("C2"), ActorId("C3"), ActorId("C999")
    initial = Input(
        text,
        {a: "Ada", b: "Bea", c: "Cy"},
        {b: PersonView(None, "traveler", 1), outsider: PersonView(None, "outsider", 0)},
        a,
        "prose",
    )
    unchanged = deepcopy(initial)
    pipe = Pipe.get(initial)
    with pytest.raises(ValueError, match="PersonView for every other declared actor"):
        pipe.prepare_view()
    assert pipe.container.people is None and pipe.container.projected is None
    assert not pipe.container.confirmed and initial == unchanged
    with pytest.raises(ValueError, match="PersonView for every other declared actor"):
        run(initial)


@pytest.mark.parametrize("mode", ["prose", "label"])
def test_empty_text_is_valid_and_materialized(mode: Literal["prose", "label"]) -> None:
    a = ActorId("C1")
    assert run(Input("", {a: "Ada"}, {}, a, mode)) == ""


@pytest.mark.parametrize("viewer", ["missing", "Player", "Narrator"])
@pytest.mark.parametrize("text", ["", "visible"])
def test_unregistered_and_reserved_viewers_fail_even_for_empty_text(viewer: str, text: str) -> None:
    names = {ActorId("C1"): "Ada", ActorId("Player"): "reserved", ActorId("Narrator"): "reserved"}
    with pytest.raises(ValueError, match="registered non-reserved"):
        run(Input(text, names, {}, ActorId(viewer), "label"))


@pytest.mark.parametrize("mode", ["invalid", "belief"])
@pytest.mark.parametrize("text", ["", "C1"])
def test_invalid_runtime_mode_fails_before_any_projection(mode: str, text: str) -> None:
    a = ActorId("C1")
    initial = Input(text, {a: "Ada"}, {}, a, "prose")
    # Simulate a malformed runtime instance without widening the public Literal
    # contract, casting, or permitting an invalid call in statically typed code.
    object.__setattr__(initial, "mode", mode)
    pipe = Pipe.get(initial)
    with pytest.raises(ValueError, match="mode"):
        pipe.prepare_view()
    assert pipe.container.people is None and pipe.container.projected is None
    assert not pipe.container.confirmed
    with pytest.raises(ValueError, match="mode"):
        run(initial)


@pytest.mark.parametrize("mode", ["prose", "label"])
def test_malformed_reference_and_own_name_reintroducing_declared_id_fail_closed(
    mode: Literal["prose", "label"],
) -> None:
    a, b = ActorId("C1"), ActorId("C2")
    # The reference produces C1; the uncovered-ID passes visit C2 first, then
    # replace C1 with its malformed canonical name C2, reintroducing a spent ID.
    initial = Input("C2", {b: "Bea", a: "C2"}, {b: PersonView(None, "C1", 1)}, a, mode)
    unchanged = deepcopy(initial)
    with pytest.raises(ValueError, match="declared actor ID"):
        run(initial)
    assert initial == unchanged
    pipe = Pipe.get(initial).prepare_view().replace_people().replace_uncovered_ids()
    assert pipe.container.projected == "C2"
    with pytest.raises(ValueError, match="declared actor ID"):
        pipe.confirm_projection()
    assert not pipe.container.confirmed
    with pytest.raises(RuntimeError, match="not completed"):
        pipe.materialize()


def test_canonical_order_is_preserved_without_retries() -> None:
    a, b = ActorId("C1"), ActorId("C2")
    with pytest.raises(ValueError, match="declared actor ID"):
        run(Input("C1", {b: "Bea", a: "C2"}, {}, a, "label"))
    assert run(Input("C1", {a: "C2", b: "Bea"}, {}, a, "label")) == "an unfamiliar person"
    with pytest.raises(ValueError, match="declared actor ID"):
        run(Input("C1", {a: "C1"}, {}, a, "label"))


def test_reintroduced_id_can_be_removed_by_the_remaining_ordered_pass() -> None:
    a, b = ActorId("C1"), ActorId("C2")
    assert (
        run(Input("C2", {a: "Ada", b: "Bea"}, {b: PersonView(None, "C1", 1)}, a, "prose")) == "Ada"
    )


def test_missing_preparation_fails_explicitly() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="input is required"):
        pipe.prepare_view()
    with pytest.raises(RuntimeError, match="prepared"):
        pipe.replace_people()
    with pytest.raises(RuntimeError, match="prepared"):
        pipe.replace_uncovered_ids()
    with pytest.raises(RuntimeError, match="prepared"):
        pipe.confirm_projection()
    with pytest.raises(RuntimeError, match="not completed"):
        pipe.materialize()
