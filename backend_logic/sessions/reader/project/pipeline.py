from typing import Self

from backend_logic.world.characters.identity.text import run as projecting
from backend_logic.world.characters.identity.text.contracts import Input as TextInput

from ..contracts import ReaderActor, ReaderDecision, ReaderScene, ReaderState
from .container import Container
from .contracts import Input
from .events import run as events
from .events.contracts import Input as EventsInput
from .history import run as history
from .history.contracts import Input as HistoryInput
from .scope import run as scoping


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_scope(self) -> Self:
        """Require input; set scope without mutating state (reader_state.py23–117).

        Reject unregistered viewer. Complete unknown identities locally without memory
        or ledger initialization. Preserve the distinct prose/label alias semantics.
        Roster uses DIRECT directed audibility, not graph closure or front membership.
        Strip the program sentinel; include viewer in eligible audience names even if
        absent from that roster. Text projection uses canonical names only to redact.
        """
        if self.container.input is None:
            raise RuntimeError("Reader scope requires state and viewer")
        self.container.scope = scoping.run(self.container.input)
        return self

    def project_history(self) -> Self:
        """Require input/scope; set detached history (source119–142).

        Schema34 carries historical ActorId/Narrator, never a current-control alias.
        Discard unknown authors. Thoughts only for
        their author; other records require audience visibility or authorship. Preserve
        source order, transformed flag and audience_origin; project labels/content and
        constrain audience labels to roster + viewer. Never copy undo/private ledgers.
        Walk history.inputs then each input.records; inherit its turn_number. An empty
        input emits no reader row. The outer input/anchor is never reader/model content.
        """
        if self.container.input is None or self.container.scope is None:
            raise RuntimeError("Reader history requires state and scope")
        self.container.history = history.run(
            HistoryInput(
                self.container.input.state.history,
                self.container.scope,
            )
        )
        return self

    def project_events(self) -> Self:
        """Require input/scope; set occurrences (source144–188).

        Stable turn ordering, witness membership, occurrence deduplication, validated
        receipts and nonblank occurrence/public reference. Front labels only through
        membership. Tags use last WITNESSED receipt, never current durable_state. Keep
        visible_sources for decisions; do not infer subject/speech bindings from fronts.
        """
        if self.container.input is None or self.container.scope is None:
            raise RuntimeError("Reader events require state and scope")
        self.container.occurrences = events.run(
            EventsInput(self.container.input.state.front_state, self.container.scope)
        )
        return self

    def project_scene(self) -> Self:
        """Require input/scope; set scene (source190–192,207–224).

        Project location/time/roster. Only viewer's position and direct zone edges;
        never publish remote movement, canonical physical_facts or body appearance.
        """
        if self.container.input is None or self.container.scope is None:
            raise RuntimeError("Reader scene requires state and scope")
        scene, scope = self.container.input.state.scene, self.container.scope

        def project(text: str) -> str:
            return projecting.run(
                TextInput(
                    text,
                    scope.canonical_names,
                    scope.people,
                    scope.viewer.routing_id,
                    "prose",
                )
            )

        positions = (
            {scope.viewer.label: project(scope.viewer_zone)}
            if scope.viewer_zone is not None
            else {}
        )
        zones = (
            {
                project(scope.viewer_zone): [
                    project(zone) for zone in scene.zones.get(scope.viewer_zone, [])
                ]
            }
            if scope.viewer_zone is not None and scene.zones
            else {}
        )
        self.container.scene = ReaderScene(
            project(scene.location),
            project(scene.time_of_day),
            [scope.labels[actor] for actor in scope.present],
            positions,
            zones,
        )
        return self

    def project_decisions(self) -> Self:
        """Require input/scope/occurrences; set decisions (source193–206).

        Only pending decisions for this viewer; dependency labels exclusively from
        occurrences.visible_sources. Routing decision IDs are structural, not prose.
        """
        if (
            self.container.input is None
            or self.container.scope is None
            or self.container.occurrences is None
        ):
            raise RuntimeError("Reader decisions require scope and observed occurrences")
        scope, occurrences = self.container.scope, self.container.occurrences
        self.container.decisions = [
            ReaderDecision(
                decision.decision_id,
                projecting.run(
                    TextInput(
                        decision.question,
                        scope.canonical_names,
                        scope.people,
                        scope.viewer.routing_id,
                        "prose",
                    )
                ),
                [
                    occurrences.visible_sources[ref]
                    for ref in decision.depends_on
                    if ref in occurrences.visible_sources
                ],
            )
            for decision in self.container.input.state.front_state.decisions
            if decision.status == "pending" and decision.actor_id == scope.viewer.routing_id
        ]
        return self

    def materialize(self) -> ReaderState:
        if (
            self.container.input is None
            or self.container.scope is None
            or self.container.history is None
            or self.container.occurrences is None
            or self.container.scene is None
            or self.container.decisions is None
        ):
            raise RuntimeError("Reader projection requires all completed sections")
        return ReaderState(
            session_id=self.container.input.state.session_id,
            viewer=self.container.scope.viewer,
            actors=[
                ReaderActor(actor, self.container.scope.labels[actor])
                for actor in self.container.scope.present
            ],
            pending_decisions=self.container.decisions,
            revision=self.container.input.state.revision,
            scene=self.container.scene,
            history=self.container.history,
            tags=self.container.occurrences.tags,
            events=self.container.occurrences.events,
            can_undo=bool(self.container.input.state.history.inputs),
            compaction_depth=len(self.container.input.state.compaction_stack),
        )
