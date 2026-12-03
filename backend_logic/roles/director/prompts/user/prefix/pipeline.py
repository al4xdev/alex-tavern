from typing import Self

from .container import Container
from .contracts import Input, UserPrefix


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_characters(self) -> Self:
        """Require empty/input; retain cast order, captured actor identities, fresh lines."""
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Character selection requires empty stage and input")
        self.container.present_ids = tuple(
            identity
            for identity in initial.characters
            if identity in initial.scene.present_characters
        )
        self.container.absent_ids = tuple(
            identity
            for identity in initial.characters
            if identity not in self.container.present_ids
        )
        self.container.local_actor_map = (
            None
            if initial.local_actors is None
            else {actor.actor_id: actor for actor in initial.local_actors}
        )
        self.container.lines = []
        self.container.stage = "selected"
        return self

    def render_present(self) -> Self:
        """Require selected; public lookup once per present actor; enforce local scope."""
        initial = self.container.input
        lines = self.container.lines
        actors = self.container.local_actor_map
        if (
            self.container.stage != "selected"
            or initial is None
            or lines is None
            or self.container.present_ids is None
            or self.container.absent_ids is None
            or (initial.local_actors is not None and actors is None)
        ):
            raise RuntimeError("Present rendering requires selected stage and intermediates")
        lines.append("CHARACTERS PRESENT:")
        for identity in self.container.present_ids:
            character = initial.characters[identity]
            lines.append(f"  NAME={initial.references.public(identity)}")
            if actors is None:
                lines.append(f"    Personality: {character.mind.personality}")
            elif identity in actors:
                lines.append("    Role: local front participant")
                lines.append(f"    Personality: {actors[identity].personality}")
            else:
                lines.append("    Role: external actor, public physical/spatial context only")
            lines.append(f"    Appearance: {character.body.physical_description}")
            lines.append(f"    Outfit: {character.body.outfit}")
        lines.append("")
        self.container.stage = "present"
        return self

    def render_absent(self) -> Self:
        """Require present; append optional elsewhere section without physical profiles."""
        initial = self.container.input
        lines = self.container.lines
        actors = self.container.local_actor_map
        if (
            self.container.stage != "present"
            or initial is None
            or lines is None
            or self.container.present_ids is None
            or self.container.absent_ids is None
            or (initial.local_actors is not None and actors is None)
        ):
            raise RuntimeError("Absent rendering requires present stage and intermediates")
        if self.container.absent_ids:
            lines.append("CHARACTERS ELSEWHERE (not in the current scene):")
            for identity in self.container.absent_ids:
                lines.append(f"  NAME={initial.references.public(identity)}")
                if actors is not None:
                    if identity in actors:
                        lines.append("    Role: local front participant")
                        lines.append(f"    Personality: {actors[identity].personality}")
                    else:
                        lines.append("    Role: external actor, identity only")
            lines.append("")
        self.container.stage = "absent"
        return self

    def render_summary(self) -> Self:
        """Require absent; append prepared public summary only, never HISTORY."""
        initial = self.container.input
        lines = self.container.lines
        if (
            self.container.stage != "absent"
            or initial is None
            or lines is None
            or self.container.present_ids is None
            or self.container.absent_ids is None
            or (initial.local_actors is not None and self.container.local_actor_map is None)
        ):
            raise RuntimeError("Summary rendering requires absent stage and intermediates")
        summary = initial.story_summary.strip()
        if summary:
            lines.append(
                "STORY SO FAR:"
                if initial.local_actors is None
                else "SHARED PUBLIC COMPACT WORLD HISTORY:"
            )
            lines.append(f"  {summary}")
            lines.append("")
        self.container.stage = "summary"
        return self

    def materialize(self) -> UserPrefix:
        if self.container.stage != "summary" or self.container.lines is None:
            raise RuntimeError("User prefix has not completed")
        return UserPrefix(self.container.lines)
