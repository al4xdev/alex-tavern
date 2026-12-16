"""Authored scenario decoding through the production run, without mocked decoder methods."""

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
from backend_logic.catalog.scenarios.decode.contracts import Input
from backend_logic.catalog.scenarios.decode.pipeline import Pipe
from backend_logic.catalog.scenarios.decode.run import run
from backend_logic.storage.files import JsonValue


def test_complete_authored_document_preserves_values_and_order() -> None:
    document: dict[str, JsonValue] = {
        "controlled_character_id": "second",
        "characters": {
            "first": {
                "mind": {
                    "name": "Mira",
                    "personality": "wary",
                    "knowledge": ["private suspicion", "another memory"],
                    "current_mood": "curious",
                },
                "body": {
                    "name": "Hooded stranger",
                    "physical_description": "tall",
                    "outfit": "grey cloak",
                },
            },
            "second": {"mind": {"name": "Ivo"}, "body": {"name": "Ivo"}},
        },
        "scene": {
            "location": "  Orchard  ",
            "time_of_day": "dusk",
            "present_characters": ["second", "first"],
            "physical_facts": {"weather": "rain"},
            "zones": {"near": ["far"], "far": []},
            "positions": {"first": "far", "second": "near"},
        },
        "narrator_directives": "Keep the weather uncertain.",
        "scenario_name": "orchard",
        "character_preset_ids": {"second": "ivo", "first": "mira"},
        "physical_entities": [
            {
                "entity_id": "gate",
                "key": "orchard.gate",
                "kind": "passage",
                "scene_key": "orchard",
                "dimensions": {"aperture": "ajar", "security": "unlocked"},
            },
            {"entity_id": "first", "key": "mira", "kind": "actor", "dimensions": {}},
        ],
    }
    before = deepcopy(document)
    result = run(Input(document)).definition
    assert result == ScenarioDefinition(
        controlled_character_id="second",
        characters={
            "first": CharacterDefinition(
                MindDefinition("Mira", "wary", ["private suspicion", "another memory"], "curious"),
                BodyDefinition("Hooded stranger", "tall", "grey cloak"),
            ),
            "second": CharacterDefinition(MindDefinition("Ivo"), BodyDefinition("Ivo")),
        },
        scene=SceneDefinition(
            location="  Orchard  ",
            time_of_day="dusk",
            present_characters=["second", "first"],
            physical_facts={"weather": "rain"},
            zones={"near": ["far"], "far": []},
            positions={"first": "far", "second": "near"},
        ),
        narrator_directives="Keep the weather uncertain.",
        scenario_name="orchard",
        character_preset_ids={"second": "ivo", "first": "mira"},
        physical_entities=[
            PhysicalEntityDefinition(
                "gate",
                "orchard.gate",
                "passage",
                "orchard",
                {"aperture": "ajar", "security": "unlocked"},
            ),
            PhysicalEntityDefinition("first", "mira", "actor", None, {}),
        ],
    )
    assert result.characters is not None
    assert list(result.characters) == ["first", "second"]
    assert list(result.character_preset_ids) == ["second", "first"]
    assert document == before

    result.characters["first"].mind.knowledge.append("new private memory")
    assert result.scene is not None
    result.scene.present_characters.reverse()
    result.scene.physical_facts["weather"] = "sun"
    assert result.scene.zones is not None and result.scene.positions is not None
    result.scene.zones["near"].append("outside")
    result.scene.positions["first"] = "near"
    result.character_preset_ids["first"] = "replacement"
    assert result.physical_entities is not None
    result.physical_entities[0].dimensions["aperture"] = "open"
    assert document == before
    assert run(Input(document)).definition != result


def test_omitted_nullable_and_empty_authored_fields_are_distinct() -> None:
    assert run(Input({})).definition == ScenarioDefinition()
    nullable: dict[str, JsonValue] = {
        "controlled_character_id": None,
        "characters": None,
        "scene": None,
        "narrator_directives": None,
        "scenario_name": None,
        "physical_entities": None,
    }
    assert run(Input(nullable)).definition == ScenarioDefinition()
    explicit: dict[str, JsonValue] = {
        "controlled_character_id": "",
        "characters": {},
        "scene": {},
        "narrator_directives": "",
        "scenario_name": "",
        "character_preset_ids": {},
        "physical_entities": [],
    }
    assert run(Input(explicit)).definition == ScenarioDefinition(
        controlled_character_id="",
        characters={},
        scene=SceneDefinition(),
        narrator_directives="",
        scenario_name="",
        physical_entities=[],
    )


def test_character_defaults_and_ignored_model_extras_match_authoring_source() -> None:
    document: JsonValue = {
        "ignored_root": {"opaque": 123},
        "characters": {
            "c": {
                "ignored_character": True,
                "mind": {"name": "", "ignored_mind": None},
                "body": {"name": "visible", "ignored_body": []},
            }
        },
        "scene": {"ignored_scene": "not a physical fact"},
    }
    assert run(Input(document)).definition == ScenarioDefinition(
        characters={"c": CharacterDefinition(MindDefinition(""), BodyDefinition("visible"))},
        scene=SceneDefinition(),
    )


def test_source_authoring_shape_does_not_admit_world_or_resolve_links() -> None:
    document: JsonValue = {
        "controlled_character_id": "absent",
        "character_preset_ids": {"a": "same", "b": "same"},
        "scene": {"present_characters": ["absent", "absent"], "positions": {"x": "unknown"}},
        "physical_entities": [
            {"entity_id": "", "key": "", "kind": "actor", "dimensions": {"aperture": "pending"}}
        ],
    }
    result = run(Input(document)).definition
    assert result.controlled_character_id == "absent"
    assert result.character_preset_ids == {"a": "same", "b": "same"}
    assert result.scene == SceneDefinition(
        present_characters=["absent", "absent"], positions={"x": "unknown"}
    )
    assert result.physical_entities == [
        PhysicalEntityDefinition("", "", "actor", None, {"aperture": "pending"})
    ]


def test_rejects_non_object_roots_without_coercion() -> None:
    invalid: list[JsonValue] = [None, True, 0, 1.5, "{}", [], ["field", "value"]]
    for document in invalid:
        pipe = Pipe.get(Input(document))
        with pytest.raises(ValueError, match="requires an object"):
            pipe.require_object()
        assert pipe.container.object_fields is None
        assert pipe.container.definition is None


def test_rejects_invalid_authored_field_shapes_without_partial_definition() -> None:
    invalid: list[JsonValue] = [
        {"controlled_character_id": 1},
        {"scenario_name": False},
        {"narrator_directives": []},
        {"characters": []},
        {"characters": {"c": None}},
        {"characters": {"c": {"mind": {}, "body": {"name": "B"}}}},
        {"characters": {"c": {"mind": {"name": "A"}}}},
        {"characters": {"c": {"mind": {"name": "A"}, "body": {"name": None}}}},
        {"characters": {"c": {"mind": {"name": "A", "knowledge": [1]}, "body": {"name": "B"}}}},
        {"characters": {"c": {"mind": {"name": "A", "personality": None}, "body": {"name": "B"}}}},
        {"scene": []},
        {"scene": {"location": None}},
        {"scene": {"present_characters": "c"}},
        {"scene": {"physical_facts": {"rain": True}}},
        {"scene": {"zones": {"hall": "garden"}}},
        {"scene": {"zones": {"hall": [None]}}},
        {"scene": {"positions": {"c": 1}}},
        {"character_preset_ids": None},
        {"character_preset_ids": {"c": False}},
        {"physical_entities": {}},
        {"physical_entities": [None]},
        {"physical_entities": [{}]},
    ]
    for document in invalid:
        pipe = Pipe.get(Input(document)).require_object()
        with pytest.raises(ValueError):
            pipe.decode_authored_fields()
        assert pipe.container.definition is None
        with pytest.raises(RuntimeError, match="requires a definition"):
            pipe.materialize()


def test_physical_manifest_closed_keys_and_required_fields() -> None:
    valid: dict[str, JsonValue] = {
        "entity_id": "door",
        "key": "door.key",
        "kind": "passage",
        "dimensions": {"aperture": "closed"},
    }
    invalid_changes: list[dict[str, JsonValue]] = [
        {"entity_id": None},
        {"key": 7},
        {"kind": "door"},
        {"scene_key": False},
        {"dimensions": None},
        {"dimensions": {"unknown": "state"}},
        {"dimensions": {"aperture": 1}},
        {"registered_turn_number": 0},
        {"extra": None},
    ]
    for change in invalid_changes:
        item = valid | change
        with pytest.raises(ValueError):
            run(Input({"physical_entities": [item]}))
    for required in ("entity_id", "key", "kind", "dimensions"):
        item = {key: value for key, value in valid.items() if key != required}
        with pytest.raises(ValueError):
            run(Input({"physical_entities": [item]}))


def test_physical_vocabulary_and_nullable_scene_key() -> None:
    dimensions: dict[str, JsonValue] = {
        "vitality": "active",
        "aperture": "ajar",
        "security": "locked",
        "integrity": "damaged",
        "traversability": "clear",
        "resource": "ready",
    }
    for kind in ("actor", "passage", "container", "object", "structure"):
        result = run(
            Input(
                {
                    "physical_entities": [
                        {
                            "entity_id": "e",
                            "key": "k",
                            "kind": kind,
                            "scene_key": None,
                            "dimensions": dimensions,
                        }
                    ]
                }
            )
        ).definition
        assert result.physical_entities is not None
        assert result.physical_entities[0].kind == kind
        assert result.physical_entities[0].scene_key is None
        assert result.physical_entities[0].dimensions == dimensions


def test_preconditions_and_valid_mid_pipeline_fixture() -> None:
    empty = Pipe()
    assert empty.container.input is None
    assert empty.container.object_fields is None
    assert empty.container.definition is None
    with pytest.raises(RuntimeError, match="requires input"):
        empty.require_object()
    with pytest.raises(RuntimeError, match="requires object fields"):
        empty.decode_authored_fields()
    with pytest.raises(RuntimeError, match="requires a definition"):
        empty.materialize()

    pipe = Pipe.get(Input({"scene": {"location": "bridge"}}))
    assert pipe.require_object() is pipe
    assert pipe.container.object_fields == {"scene": {"location": "bridge"}}
    assert pipe.decode_authored_fields() is pipe
    expected = ScenarioDefinition(scene=SceneDefinition(location="bridge"))
    assert pipe.materialize().definition == expected
    assert pipe.materialize().definition is pipe.container.definition

    segment = Pipe()
    segment.container.object_fields = {"scene": {"time_of_day": "morning"}}
    segment.decode_authored_fields()
    assert segment.materialize().definition == ScenarioDefinition(
        scene=SceneDefinition(time_of_day="morning")
    )


def test_unauthored_zone_graph_stays_distinct_from_an_empty_one() -> None:
    """Ref returns the scenario document verbatim: absent zones/positions stay absent."""
    absent = run(Input({"scene": {"location": "Hall"}})).definition
    empty = run(Input({"scene": {"location": "Hall", "zones": {}, "positions": {}}})).definition
    assert absent.scene is not None and empty.scene is not None
    assert absent.scene.zones is None and absent.scene.positions is None
    assert empty.scene.zones == {} and empty.scene.positions == {}
