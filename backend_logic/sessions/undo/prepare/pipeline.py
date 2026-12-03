from copy import deepcopy
from typing import Self

from ...compaction.checkpoint.admit import run as admission
from ...compaction.checkpoint.admit.contracts import Input as CheckpointInput
from .container import Container
from .contracts import Input, NoUndo, Output, UndoDraft


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_input(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Undo selection requires loaded state")
        history = self.container.input.state.history
        history.validate()
        self.container.owned = history.inputs[-1] if history.inputs else None
        self.container.selected = True
        return self

    def confirm_checkpoint(self) -> Self:
        if self.container.input is None or not self.container.selected:
            raise RuntimeError("Undo checkpoint admission requires input selection")
        owned = self.container.owned
        checkpoint = self.container.input.checkpoint
        binding = owned.automatic_compaction_checkpoint_id if owned is not None else None
        if binding is None:
            if checkpoint is not None:
                raise ValueError("Undo received a checkpoint not owned by its input")
        else:
            stack = self.container.input.state.compaction_stack
            if not stack or stack[-1].checkpoint_id != binding:
                raise ValueError("Restore newer compaction before undoing its parent input")
            entry = stack[-1]
            if (
                owned is None
                or entry.trigger != "automatic"
                or entry.max_turn_number + 1 != owned.turn_number
            ):
                raise ValueError("Input does not own this automatic checkpoint")
            if checkpoint is None:
                raise ValueError("Undo requires its owned automatic checkpoint")
            self.container.restored_history = admission.run(
                CheckpointInput(
                    checkpoint, entry, stack[-2].checkpoint_id if len(stack) > 1 else None
                )
            )
        self.container.checkpoint_confirmed = True
        return self

    def restore_history(self) -> Self:
        if (
            self.container.input is None
            or self.container.owned is None
            or not self.container.checkpoint_confirmed
        ):
            raise RuntimeError("Undo history restoration requires an admitted input")
        candidate = deepcopy(self.container.input.state)
        candidate.history.inputs.pop()
        if self.container.restored_history is not None:
            checkpoint = self.container.input.checkpoint
            if checkpoint is None:
                raise RuntimeError("Restored history requires its checkpoint summary")
            candidate.history = deepcopy(self.container.restored_history)
            candidate.story_summary = checkpoint.before_story_summary
            candidate.compaction_stack.pop()
        self.container.candidate = candidate
        return self

    def restore_domain(self) -> Self:
        """Restore owned.before into the detached candidate; no revision, hooks or I/O.

        Source runner3225–3249: deep-copy scene, plugins, perspectives, dispositions,
        durable/front state, presence edits, direction; restore tick/drive counter.
        Only existing characters get outfit/physical_description and current mood;
        preserve later body.name and all other mind fields, identities and control.
        Schema33 additionally restores watcher, an explicitly documented undo fix.
        Do NOT overwrite history/summary/stack prepared above; set domain_restored.
        """
        if (
            self.container.candidate is None
            or self.container.owned is None
            or not self.container.checkpoint_confirmed
        ):
            raise RuntimeError("Undo domain restoration requires an admitted input and candidate")
        candidate = self.container.candidate
        before = self.container.owned.before
        candidate.scene = deepcopy(before.scene)
        for actor, body in before.bodies.items():
            if actor in candidate.characters:
                candidate.characters[actor].body.outfit = body.outfit
                candidate.characters[actor].body.physical_description = body.physical_description
        for actor, mood in before.moods.items():
            if actor in candidate.characters:
                candidate.characters[actor].mind.current_mood = mood
        candidate.plugin_state = deepcopy(before.plugins)
        candidate.character_perspectives = deepcopy(before.perspectives)
        candidate.dispositions = deepcopy(before.dispositions)
        candidate.durable_state = deepcopy(before.durable_state)
        candidate.front_state = deepcopy(before.front_state)
        candidate.presence_edit_stack = deepcopy(before.presence_edits)
        candidate.narrative_tick = before.narrative_tick
        candidate.turns_since_injected_event = before.turns_since_injected_event
        candidate.direction = deepcopy(before.direction)
        candidate.watcher = deepcopy(before.watcher)
        self.container.domain_restored = True
        return self

    def materialize(self) -> Output:
        if not self.container.selected or not self.container.checkpoint_confirmed:
            raise RuntimeError("Undo requires completed selection and checkpoint admission")
        if self.container.owned is None:
            return NoUndo()
        if self.container.candidate is None or not self.container.domain_restored:
            raise RuntimeError("Undo requires completed domain restoration")
        return UndoDraft(
            self.container.candidate,
            self.container.owned.turn_number,
            len(self.container.owned.records),
        )
