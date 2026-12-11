"""Cast helpers shared by request resolution and the session draft (two real consumers)."""

from typing import Literal

from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind


def character_from_preset(view_character: object) -> Character:
    from backend_logic.catalog.characters.contracts import CharacterDefinition

    if not isinstance(view_character, CharacterDefinition):
        raise RuntimeError("Preset view must supply CharacterDefinition")
    return Character(
        mind=Mind(
            name=view_character.mind.name,
            personality=view_character.mind.personality,
            knowledge=list(view_character.mind.knowledge),
            current_mood=view_character.mind.current_mood,
        ),
        body=Body(
            name=view_character.body.name,
            physical_description=view_character.body.physical_description,
            outfit=view_character.body.outfit,
        ),
    )


def presence_entries(raw: list[str]) -> list[ActorId | Literal["Player"]]:
    return ["Player" if item == "Player" else ActorId(item) for item in raw]
