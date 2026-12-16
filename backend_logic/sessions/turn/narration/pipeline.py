import asyncio
from typing import Self

from backend_logic.roles.prose.render.contracts import (
    Input as RenderInput,
)
from backend_logic.roles.prose.render.contracts import (
    ModelCall,
    visible_prose_events,
    visible_prose_history,
)
from backend_logic.roles.prose.render.run import run as rendering_prose
from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.perception.clusters.contracts import Input as ClusterInput
from backend_logic.world.perception.clusters.run import run as computing_clusters
from backend_logic.world.perception.scope.contracts import ScopedEvent

from .container import Container, RenderTarget, Stage
from .contracts import Input, Output, PreparePerspective


def _has_events(events: tuple[ScopedEvent, ...], members: frozenset[ActorId]) -> bool:
    return any(any(m in ev.witnesses or m == ev.subject for m in members) for ev in events)


def refine_clusters(initial: Input) -> tuple[RenderTarget, ...]:
    state = initial.state
    raw_clusters = computing_clusters(ClusterInput(state.scene, state.characters)).clusters
    if not raw_clusters:
        return (RenderTarget(None, None),)
    controlled = state.control.controlled_character_id
    refined: list[tuple[frozenset[ActorId], frozenset[ActorId]]] = []
    for parent_tuple in raw_clusters:
        parent = frozenset(parent_tuple)
        if controlled not in parent and (
            len(parent) == 1 or not _has_events(initial.events, parent)
        ):
            continue
        groups: dict[
            tuple[
                tuple[int, ...],
                tuple[int, ...],
                tuple[ActorId, ...],
                tuple[ActorId, ...],
            ],
            set[ActorId],
        ] = {}
        for viewer in parent_tuple:
            readers = frozenset({viewer})
            hist_scope = tuple(id(r) for r in visible_prose_history(state.history, readers))
            ev_scope = tuple(id(e) for e in visible_prose_events(initial.events, readers))
            cluster_info = computing_clusters(ClusterInput(state.scene, state.characters, readers))
            stage_scope = tuple(sorted(cluster_info.perceptible_cast & parent))
            body_scope = tuple(sorted(cluster_info.visible_body_cast))
            groups.setdefault((hist_scope, ev_scope, stage_scope, body_scope), set()).add(viewer)
        for group_set in groups.values():
            frozen = frozenset(group_set)
            if controlled in frozen or _has_events(initial.events, frozen):
                refined.append((frozen, parent))
    if len(raw_clusters) == 1 and len(refined) == 1 and refined[0][0] == frozenset(raw_clusters[0]):
        return (RenderTarget(None, None),)
    return tuple(
        RenderTarget(
            group,
            parent if group != parent else None,
        )
        for group, parent in refined
    )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Turn-narration step requires stage {stage}")

    def plan_clusters(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Turn narration requires input")
        state = initial.state
        controlled = state.control.controlled_character_id
        prepare_list: list[ActorId] = []
        for speaker in initial.queue:
            if (
                speaker != "Narrator"
                and speaker != controlled
                and speaker in state.characters
                and speaker in state.scene.present_characters
                and speaker not in prepare_list
            ):
                prepare_list.append(speaker)
        self.container.prepare_ids = tuple(prepare_list)
        if initial.multi_beat and not initial.events:
            self.container.targets = ()
        else:
            self.container.targets = refine_clusters(initial)
        self.container.stage = "clustered"
        return self

    async def render_and_prepare(
        self,
        *,
        call: ModelCall,
        prepare_perspective: PreparePerspective | None = None,
    ) -> Self:
        self._require("clustered")
        initial, targets, prepare_ids = (
            self.container.input,
            self.container.targets,
            self.container.prepare_ids,
        )
        if initial is None or targets is None or prepare_ids is None:
            raise RuntimeError("Turn narration render requires planned clusters")

        async def noop_prepare(_viewer: ActorId, _step: int, /) -> None:
            return None

        prep = prepare_perspective or noop_prepare
        if not targets:
            await asyncio.gather(*(prep(viewer, initial.step) for viewer in prepare_ids))
            self.container.output = Output("", [], ())
            self.container.stage = "rendered"
            return self

        state = initial.state
        controlled = state.control.controlled_character_id
        blocking = initial.blocking or None

        render_coros = [
            rendering_prose(
                RenderInput(
                    scene=state.scene,
                    characters=state.characters,
                    history=state.history,
                    events=initial.events,
                    session_id=state.session_id,
                    turn_number=initial.step,
                    output_tokens=initial.output_tokens,
                    context_max=initial.context_max,
                    min_words=initial.min_words,
                    viewers=target.viewers,
                    blocking=blocking,
                    staging_viewers=target.staging_viewers,
                ),
                call=call,
            )
            for target in targets
        ]
        results = await asyncio.gather(
            *render_coros,
            *(prep(viewer, initial.step) for viewer in prepare_ids),
        )
        rendered_texts = results[: len(targets)]
        records: list[HistoryRecord] = []
        player_narration = ""
        for target, text in zip(targets, rendered_texts, strict=True):
            narration = str(text or "")
            if not narration:
                continue
            if target.viewers is None:
                audience: list[ActorId] | None = None
                player_narration = narration
                records.append(
                    HistoryRecord("Narrator", narration, "narration", False, audience, "zone")
                )
            else:
                audience = sorted(target.viewers)
                records.append(
                    HistoryRecord("Narrator", narration, "narration", False, audience, "cluster")
                )
                if controlled in target.viewers:
                    player_narration = narration
        self.container.output = Output(
            player_narration=player_narration,
            records=records,
            clusters=tuple(target.viewers for target in targets),
        )
        self.container.stage = "rendered"
        return self

    def materialize(self) -> Output:
        self._require("rendered")
        if self.container.output is None:
            raise RuntimeError("Turn narration has not completed rendering")
        return self.container.output
