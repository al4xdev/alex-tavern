from typing import Self

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.identity.text import run as projecting
from backend_logic.world.characters.identity.text.contracts import Input as TextInput
from backend_logic.world.characters.perspective import PersonView

from ...contracts import ReaderActor
from ..contracts import Input, Scope
from .container import Container
from .contracts import Identities


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def capture_identities(self) -> Self:
        """Source reader_state23–41/92–109. Require input, fill detached Identities.

        Reject unregistered/reserved viewer. Names use mind.name, not private sheets.
        For each OTHER current cast actor in cast order, copy its PersonView from
        viewer ledger or use (None, 'an unfamiliar person', 0). Never initialize or
        mutate ledgers; no memory copies. Viewer has no self PersonView here.
        Roster keeps present known actors in presence order, excluding Player.
        Without zones include all; WITH zones require placed viewer and actor in
        {viewer zone, direct outgoing edges}. Missing viewer placement => EMPTY
        roster (deliberately differs from input recording's shared-space rule).
        No reverse/transitive/front-membership inference. Copy viewer zone/present.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Reader identities require state and viewer")
        state, viewer = initial.state, initial.viewer_id
        if viewer in {"Player", "Narrator"} or viewer not in state.characters:
            raise ValueError("Reader viewer must be a registered nonreserved actor")
        names = {actor: character.mind.name for actor, character in state.characters.items()}
        existing = state.character_perspectives.get(viewer)
        people: dict[ActorId, PersonView] = {}
        for actor in state.characters:
            if actor == viewer:
                continue
            view = existing.people.get(actor) if existing is not None else None
            people[actor] = (
                PersonView(view.known_name, view.reference, view.source_turn)
                if view is not None
                else PersonView(None, "an unfamiliar person", 0)
            )
        scene = state.scene
        viewer_zone = scene.positions.get(viewer)
        reachable = (
            {viewer_zone, *scene.zones.get(viewer_zone, [])}
            if viewer_zone is not None and scene.zones
            else set()
        )
        present = [
            actor
            for actor in scene.present_characters
            if actor != "Player"
            and actor in names
            and (
                not scene.zones
                or (viewer_zone is not None and scene.positions.get(actor) in reachable)
            )
        ]
        self.container.identities = Identities(names, people, viewer, viewer_zone, present)
        return self

    def project_labels(self) -> Self:
        identities = self.container.identities
        if identities is None:
            raise RuntimeError("Reader labels require captured identities")
        labels: dict[ActorId, str] = {}
        for actor, canonical in identities.canonical_names.items():
            raw = canonical
            if actor != identities.viewer_id:
                view = identities.people[actor]
                raw = view.known_name or view.reference
            labels[actor] = projecting.run(
                TextInput(
                    raw,
                    identities.canonical_names,
                    identities.people,
                    identities.viewer_id,
                    "label",
                )
            )
        self.container.labels = labels
        return self

    def materialize(self) -> Scope:
        identities, labels = self.container.identities, self.container.labels
        if identities is None or labels is None:
            raise RuntimeError("Reader scope has not completed")
        return Scope(
            identities.canonical_names,
            identities.people,
            labels,
            ReaderActor(identities.viewer_id, labels[identities.viewer_id]),
            identities.viewer_zone,
            identities.present,
        )
