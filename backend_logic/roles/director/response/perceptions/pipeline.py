from typing import Self

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import EventKind
from backend_logic.world.perception.scope import run as scoping
from backend_logic.world.perception.scope.contracts import Input as ScopeInput
from backend_logic.world.perception.scope.contracts import (
    ProposedEvent,
    ScopedEvent,
    SourceIndex,
    Subject,
)

from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def capture_references(self) -> Self:
        """Source director_references23–47. Require input; fixed ValueError for bad refs.

        Copy ALL cast names; require nonblank, unique exact public names, neither
        Player nor Narrator. Do not strip/alias/casefold names. Registered IDs must be
        nonreserved too. Every non-Player presence item and every position key must
        belong to cast. Present = intersection of cast and scene presence. No control,
        body/mind map, state mutation or JSON roundtrip. Publish detached names,
        public_to_id/present only after validation. Empty valid cast is allowed.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Director perception references require input")
        names = dict(initial.canonical_names)
        public_to_id: dict[str, ActorId] = {}
        for identity, name in names.items():
            if (
                identity in {"Player", "Narrator"}
                or not isinstance(name, str)
                or not name.strip()
                or name in {"Player", "Narrator"}
                or name in public_to_id
            ):
                raise ValueError("Invalid Director perception references")
            public_to_id[name] = identity
        if any(
            actor != "Player" and actor not in names for actor in initial.scene.present_characters
        ) or any(actor not in names for actor in initial.scene.positions):
            raise ValueError("Invalid Director perception references")
        present = {actor for actor in names if actor in initial.scene.present_characters}
        self.container.names = names
        self.container.public_to_id = public_to_id
        self.container.present = present
        return self

    def decode_proposals(self) -> Self:
        """Require captured input/names/public_to_id/present. Foreign non-list => ().

        Scan ALL wire entries BEFORE the world's cap, retaining original positions.
        Nonobjects ignored. For EACH object, resolve any PRESENT subject_id first
        (Narrator allowed), then EVERY member of a LIST witness_ids (Narrator forbidden).
        Unknown/nonstring/absent actor ref fails fixed ValueError, even in malformed
        event-kind/content rows or seventh/later events. Exact public names only:
        no internal-ID fallback, aliases, casefold/trim or rewriting authored content.
        A missing subject or non-list witnesses remains structurally incomplete,
        but other present reference fields must still be checked before dropping it.
        THEN keep only five known EventKinds, string content, subject and witness list.
        Preserve blank/raw content and witness duplicates for the actual world child;
        source selects/strips later. Extra fields ignored. Produce precise ProposedEvent
        records, never a canonical-domain JSON bag. No source-map caller mutation/I/O.
        """
        initial, names, public_to_id, present = (
            self.container.input,
            self.container.names,
            self.container.public_to_id,
            self.container.present,
        )
        if initial is None or names is None or public_to_id is None or present is None:
            raise RuntimeError("Director perception decoding requires captured references")
        if not isinstance(initial.raw_events, list):
            self.container.proposals = ()
            return self
        proposals: list[ProposedEvent] = []
        for index, item in enumerate(initial.raw_events):
            if not isinstance(item, dict):
                continue
            subject: Subject | None = None
            if "subject_id" in item:
                reference = item["subject_id"]
                if reference == "Narrator":
                    subject = "Narrator"
                else:
                    if not isinstance(reference, str) or reference not in public_to_id:
                        raise ValueError("Invalid Director perception references")
                    identity = public_to_id[reference]
                    if identity not in present:
                        raise ValueError("Invalid Director perception references")
                    subject = identity
            raw_witnesses = item.get("witness_ids")
            witnesses: list[ActorId] | None = None
            if isinstance(raw_witnesses, list):
                witnesses = []
                for reference in raw_witnesses:
                    if not isinstance(reference, str) or reference not in public_to_id:
                        raise ValueError("Invalid Director perception references")
                    identity = public_to_id[reference]
                    if identity not in present:
                        raise ValueError("Invalid Director perception references")
                    witnesses.append(identity)
            # References are checked even when this row will not survive selection.
            raw_kind = item.get("event_kind")
            kind: EventKind
            if raw_kind == "observation":
                kind = "observation"
            elif raw_kind == "audible_speech":
                kind = "audible_speech"
            elif raw_kind == "identity_claim":
                kind = "identity_claim"
            elif raw_kind == "physical_outcome":
                kind = "physical_outcome"
            elif raw_kind == "scene_change":
                kind = "scene_change"
            else:
                continue
            content = item.get("content")
            if subject is None or witnesses is None or not isinstance(content, str):
                continue
            proposals.append(
                ProposedEvent(SourceIndex(index), kind, subject, content, tuple(witnesses))
            )
        self.container.proposals = tuple(proposals)
        return self

    def scope_occurrences(self) -> Self:
        initial, names, proposals = (
            self.container.input,
            self.container.names,
            self.container.proposals,
        )
        if initial is None or names is None or proposals is None:
            raise RuntimeError("Director perception scoping requires decoded proposals")
        self.container.scoped = scoping.run(ScopeInput(proposals, initial.scene, tuple(names)))
        return self

    def materialize(self) -> tuple[ScopedEvent, ...]:
        if self.container.scoped is None:
            raise RuntimeError("Director perceptions require completed scope")
        return self.container.scoped
