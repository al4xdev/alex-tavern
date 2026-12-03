"""Source-derived authored-scenario serialization, without importing the original app."""

from copy import deepcopy

import pytest

from backend_logic.catalog.characters.contracts import (
    BodyDefinition,
    CharacterDefinition,
    MindDefinition,
)
from backend_logic.catalog.scenarios.contracts import (
    PhysicalEntityDefinition,
    ScenarioDefinition,
    SceneDefinition,
)
from backend_logic.catalog.scenarios.save.encode.pipeline import Pipe
from backend_logic.catalog.scenarios.save.encode.run import run
from backend_logic.storage.files import JsonValue


def authored_scenario() -> ScenarioDefinition:
    return ScenarioDefinition(
        controlled_character_id="C2",
        characters={
            "C2": CharacterDefinition(
                MindDefinition("Lúcia", "patient", ["Private prior"], "curious"),
                BodyDefinition("Visitor", "tall", "blue coat"),
            ),
            "C1": CharacterDefinition(MindDefinition("Rui"), BodyDefinition("Guard")),
        },
        scene=SceneDefinition(
            location="Estação",
            time_of_day="dawn",
            present_characters=["C2", "C1"],
            physical_facts={"gate": "closed"},
            zones={"platform": ["hall"], "hall": []},
            positions={"C2": "platform", "C1": "hall"},
        ),
        narrator_directives="Keep the fog.",
        scenario_name="Arrival",
        character_preset_ids={"C2": "visitor", "C1": "guard"},
        physical_entities=[
            PhysicalEntityDefinition("E1", "gate", "passage", "gate", {"aperture": "closed"}),
            PhysicalEntityDefinition("E2", "lamp", "object", None, {"integrity": "intact"}),
        ],
    )


def expected_document() -> dict[str, JsonValue]:
    # main.py:306-350 declares these fields; put_scenario uses exclude_none=True.
    return {
        "controlled_character_id": "C2",
        "characters": {
            "C2": {
                "mind": {
                    "name": "Lúcia",
                    "personality": "patient",
                    "knowledge": ["Private prior"],
                    "current_mood": "curious",
                },
                "body": {"name": "Visitor", "physical_description": "tall", "outfit": "blue coat"},
            },
            "C1": {
                "mind": {"name": "Rui", "personality": "", "knowledge": [], "current_mood": ""},
                "body": {"name": "Guard", "physical_description": "", "outfit": ""},
            },
        },
        "scene": {
            "location": "Estação",
            "time_of_day": "dawn",
            "present_characters": ["C2", "C1"],
            "physical_facts": {"gate": "closed"},
            "zones": {"platform": ["hall"], "hall": []},
            "positions": {"C2": "platform", "C1": "hall"},
        },
        "narrator_directives": "Keep the fog.",
        "scenario_name": "Arrival",
        "character_preset_ids": {"C2": "visitor", "C1": "guard"},
        "physical_entities": [
            {
                "entity_id": "E1",
                "key": "gate",
                "kind": "passage",
                "scene_key": "gate",
                "dimensions": {"aperture": "closed"},
            },
            {
                "entity_id": "E2",
                "key": "lamp",
                "kind": "object",
                "dimensions": {"integrity": "intact"},
            },
        ],
    }


def test_run_encodes_complete_authoring_without_projection_or_resolution() -> None:
    initial = authored_scenario()
    before = deepcopy(initial)
    document = run(initial).document
    assert document == expected_document()
    assert initial == before
    characters = document["characters"]
    assert isinstance(characters, dict)
    assert list(characters) == ["C2", "C1"]
    assert list(document) == list(expected_document())


def test_omit_none_preserves_defaults_and_explicit_empty_values() -> None:
    assert run(ScenarioDefinition()).document == {"character_preset_ids": {}}
    assert run(
        ScenarioDefinition(
            controlled_character_id="",
            characters={},
            scene=SceneDefinition(zones={}, positions={}),
            narrator_directives="",
            scenario_name="",
            physical_entities=[],
        )
    ).document == {
        "controlled_character_id": "",
        "characters": {},
        "scene": {
            "location": "",
            "time_of_day": "",
            "present_characters": [],
            "physical_facts": {},
            "zones": {},
            "positions": {},
        },
        "narrator_directives": "",
        "scenario_name": "",
        "character_preset_ids": {},
        "physical_entities": [],
    }


def test_explicit_false_retains_root_and_nested_none() -> None:
    document = Pipe.get(ScenarioDefinition()).encode_authored_fields(omit_none=False).materialize()
    assert document.document == {
        "controlled_character_id": None,
        "characters": None,
        "scene": None,
        "narrator_directives": None,
        "scenario_name": None,
        "character_preset_ids": {},
        "physical_entities": None,
    }
    initial = authored_scenario()
    expected = expected_document()
    entities = expected["physical_entities"]
    assert isinstance(entities, list)
    entity = entities[1]
    assert isinstance(entity, dict)
    entity["scene_key"] = None
    assert (
        Pipe.get(initial).encode_authored_fields(omit_none=False).materialize().document == expected
    )


def test_encoding_copies_every_mutable_authored_collection() -> None:
    initial = authored_scenario()
    document = run(initial).document
    assert initial.characters is not None
    assert initial.scene is not None
    assert initial.physical_entities is not None
    initial.characters["C2"].mind.knowledge.append("Changed")
    initial.characters["C2"].body.name = "Changed"
    initial.characters.clear()
    initial.scene.present_characters.reverse()
    initial.scene.physical_facts["gate"] = "open"
    assert initial.scene.zones is not None and initial.scene.positions is not None
    initial.scene.zones["platform"].append("yard")
    initial.scene.positions.clear()
    initial.character_preset_ids.clear()
    initial.physical_entities[0].dimensions["aperture"] = "open"
    initial.physical_entities.clear()
    assert document == expected_document()

    fresh = authored_scenario()
    before = deepcopy(fresh)
    output = run(fresh).document
    scene = output["scene"]
    assert isinstance(scene, dict)
    zones = scene["zones"]
    assert isinstance(zones, dict)
    neighbors = zones["platform"]
    assert isinstance(neighbors, list)
    neighbors.append("new zone")
    assert fresh == before
    assert run(fresh).document == expected_document()


def test_encoder_leaves_preset_validation_to_parent() -> None:
    initial = ScenarioDefinition(character_preset_ids={"C1": "same", "C2": "same"})
    assert run(initial).document == {"character_preset_ids": {"C1": "same", "C2": "same"}}


def test_missing_stages_fail_explicitly_and_empty_document_is_valid() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="encode_authored_fields requires input"):
        pipe.encode_authored_fields(omit_none=True)
    assert pipe.container.document is None
    with pytest.raises(RuntimeError, match="materialize requires document"):
        pipe.materialize()
    prepared = Pipe.get(ScenarioDefinition())
    with pytest.raises(RuntimeError, match="materialize requires document"):
        prepared.materialize()
    # A valid prepared mid-pipeline state must not be confused with None.
    pipe.container.document = {}
    assert pipe.materialize().document == {}


def test_containers_are_independent_and_materialize_does_not_reencode() -> None:
    initial = authored_scenario()
    pipe = Pipe.get(initial)
    other = Pipe.get(ScenarioDefinition())
    assert pipe.container is not other.container
    assert pipe.encode_authored_fields(omit_none=True) is pipe
    assert other.container.document is None
    first = pipe.materialize()
    initial.narrator_directives = "Not encoded yet"
    assert pipe.materialize().document is first.document
    assert first.document == expected_document()
    pipe.encode_authored_fields(omit_none=True)
    assert pipe.materialize().document["narrator_directives"] == "Not encoded yet"
    assert first.document == expected_document()
