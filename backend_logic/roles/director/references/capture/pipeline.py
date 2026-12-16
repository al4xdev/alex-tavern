from typing import Self

from .container import Container
from .contracts import Input, References


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def capture_names(self) -> Self:
        """Admit all exact mind names: nonblank, unique, not Player or Narrator."""
        if self.container.input is None:
            raise RuntimeError("Name capture requires input")
        for identity, character in self.container.input.characters.items():
            reference = character.mind.name
            if (
                not isinstance(reference, str)
                or not reference.strip()
                or reference in self.container.by_name
                or reference in {"Player", "Narrator"}
            ):
                raise ValueError("Missing, ambiguous or reserved public actor reference")
            self.container.by_name[reference] = identity
            self.container.by_id[identity] = reference
        self.container.names_checked = True
        return self

    def select_present(self) -> Self:
        """Require names; filter by scene presence in cast insertion order."""
        if self.container.input is None or not self.container.names_checked:
            raise RuntimeError("Presence selection requires admitted names")
        self.container.present = tuple(
            identity
            for identity in self.container.by_id
            if identity in self.container.input.scene.present_characters
        )
        self.container.presence_selected = True
        return self

    def validate_scene(self) -> Self:
        """Require presence; resolve every scene actor except presence's Player sentinel.

        Positions have no sentinel exception. Unknown IDs raise ValueError.
        """
        if (
            self.container.input is None
            or not self.container.names_checked
            or not self.container.presence_selected
        ):
            raise RuntimeError("Scene validation requires selected presence")
        for identity in self.container.input.scene.present_characters:
            if identity != "Player" and identity not in self.container.by_id:
                raise ValueError("Unknown canonical actor reference")
        for identity in self.container.input.scene.positions:
            if identity not in self.container.by_id:
                raise ValueError("Unknown canonical actor reference")
        self.container.scene_checked = True
        return self

    def materialize(self) -> References:
        if (
            self.container.input is None
            or not self.container.names_checked
            or not self.container.presence_selected
            or not self.container.scene_checked
        ):
            raise RuntimeError("Director reference capture has not completed")
        return References(tuple(self.container.by_id.items()), self.container.present)
