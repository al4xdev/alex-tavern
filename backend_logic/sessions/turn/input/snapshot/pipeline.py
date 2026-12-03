from copy import deepcopy
from typing import Self

from ....state.contracts import SessionState
from ....state.history import UndoSnapshot
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: SessionState) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def capture(self) -> Self:
        """Source runner474–507, plus schema33 watcher correction.

        Capture every UndoSnapshot field from the post-filter/pre-compaction state.
        Deep-copy mutable scene/bodies/plugins/perspectives/dispositions/direction/
        durable/front/presence/watcher. Moods are current_mood by actor. Tick and
        drive counter are scalars. No history, identity, control or revision reset;
        no serialization/asdict. Never alias input or another invocation.
        """
        if self.container.input is None:
            raise RuntimeError("Snapshot capture requires current state")
        state = self.container.input
        self.container.snapshot = UndoSnapshot(
            scene=deepcopy(state.scene),
            turns_since_injected_event=state.turns_since_injected_event,
            bodies={
                actor: deepcopy(character.body) for actor, character in state.characters.items()
            },
            moods={
                actor: character.mind.current_mood for actor, character in state.characters.items()
            },
            plugins=deepcopy(state.plugin_state),
            perspectives=deepcopy(state.character_perspectives),
            dispositions=deepcopy(state.dispositions),
            narrative_tick=state.narrative_tick,
            direction=deepcopy(state.direction),
            durable_state=deepcopy(state.durable_state),
            front_state=deepcopy(state.front_state),
            presence_edits=deepcopy(state.presence_edit_stack),
            watcher=deepcopy(state.watcher),
        )
        return self

    def materialize(self) -> UndoSnapshot:
        if self.container.snapshot is None:
            raise RuntimeError("Snapshot capture has not completed")
        return self.container.snapshot
