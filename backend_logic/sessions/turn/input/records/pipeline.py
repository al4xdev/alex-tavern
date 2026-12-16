from typing import Self

from backend_logic.world.scene.audience import run as scoping
from backend_logic.world.scene.audience.contracts import Input as AudienceInput

from ....state.history import HistoryRecord
from ..contracts import MoveField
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

    def scope_audience(self) -> Self:
        """Source runner4330–4345/perception26–51. ResolvedInput was session-checked.

        Audience origin is whisper iff supplied, otherwise zone. With zones and
        a known controlled subject, eligible others are present known actors that
        can perceive its zone: same zone, missing placement (source shared-space
        rule), or ONE directed edge from witness zone to subject zone. Never
        reverse/traverse edges. Public audience remains None only if all others
        eligible; otherwise sorted eligible tuple, including empty. Supplied
        audience intersects eligible plus author, sorted, never widened. No zones
        preserves supplied order. No supplied explicit authoritative-origin bypass.
        Fill audience; no state writes, bodies, model input, or visibility inference.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Input audience requires resolved input and state")
        state = initial.state
        self.container.audience = scoping.run(
            AudienceInput(
                state.scene,
                tuple(state.characters),
                state.control.controlled_character_id,
                initial.move.routing.audience,
            )
        )
        return self

    def collect(self) -> Self:
        """Source runner1718–1739: skip yields [], event is never a record.

        Otherwise append truthy speech/thought/action IN THAT ORDER, untrimmed
        (whitespace may be retained alongside another meaningful field). Schema34
        stores the actor at submission, never Player resolved by later control.
        Actor IDs are program identities; project them before prose/model boundaries.
        Thought has audience=None/origin=zone: privacy is author-only projection,
        never authority to disclose it. Speech/action use scoped audience, with
        separate mutable lists. input_transformed follows each of the three kinds.
        Records have no copied anchors; parent supplies one per input. Fill records.
        """
        initial = self.container.input
        scoped = self.container.audience
        if initial is None or scoped is None:
            raise RuntimeError("Input text collection requires resolved input and scoped audience")
        records: list[HistoryRecord] = []
        move = initial.move
        if not move.routing.skip:
            fields: tuple[tuple[MoveField, str], ...] = (
                ("speech", move.texts.speech),
                ("thought", move.texts.thought),
                ("action", move.texts.action),
            )
            for kind, content in fields:
                if content:
                    records.append(
                        HistoryRecord(
                            speaker=initial.state.control.controlled_character_id,
                            content=content,
                            content_type=kind,
                            input_transformed=kind in move.transformed_fields,
                            audience=(
                                list(scoped.recipients)
                                if kind != "thought" and scoped.recipients is not None
                                else None
                            ),
                            audience_origin="zone" if kind == "thought" else scoped.origin,
                        )
                    )
        self.container.records = records
        return self

    def materialize(self) -> list[HistoryRecord]:
        if self.container.records is None:
            raise RuntimeError("Input text collection has not completed")
        return self.container.records
