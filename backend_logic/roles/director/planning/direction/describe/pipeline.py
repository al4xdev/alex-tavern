from typing import Self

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

    def describe_global(self) -> Self:
        """Require input; header and optional premise/act summaries/current marker."""
        if self.container.input is None or self.container.global_described:
            raise RuntimeError("Global direction requires fresh input")
        self.container.lines = [
            "ROTEIRO (private direction; never reveal it or script anyone's choices):"
        ]
        if self.container.input.direction is not None:
            self.container.lines.append(f"  Premise: {self.container.input.direction.premise}")
            for index, act in enumerate(self.container.input.direction.acts):
                marker = " (current)" if index == self.container.input.direction.act_index else ""
                self.container.lines.append(f"  Act {index + 1}{marker}: {act.summary}")
        self.container.global_described = True
        return self

    def describe_front(self) -> Self:
        """Require global lines; no focus gives catalog, else require known active owner."""
        if (
            self.container.input is None
            or not self.container.global_described
            or self.container.front_described
        ):
            raise RuntimeError("Front direction requires global lines")
        if self.container.input.front_id is None:
            self.container.lines.append("  Front catalog (organization only, not a shared beat):")
            for front in self.container.input.front_state.fronts:
                if front.status == "closed":
                    continue
                names = ", ".join(
                    self.container.input.characters[cid].mind.name for cid in front.participants
                )
                self.container.lines.append(
                    f"    {front.label} [{front.status}]: {front.situation}; participants: {names}"
                )
        else:
            self.container.selected = next(
                (
                    front
                    for front in self.container.input.front_state.fronts
                    if front.front_id == self.container.input.front_id
                ),
                None,
            )
            if self.container.selected is None or self.container.selected.status != "active":
                raise ValueError("Director focus requires a known active front")
            self.container.lines.append(
                f"  Focus: {self.container.selected.label}; "
                f"situation: {self.container.selected.situation}"
            )
            self.container.lines.append(
                "  Participants: "
                + ", ".join(
                    self.container.input.characters[cid].mind.name
                    for cid in self.container.selected.participants
                )
            )
        self.container.front_described = True
        return self

    def describe_beat(self) -> Self:
        """Require front lines; selected first active beat only, conditions/attainment exact."""
        if (
            self.container.input is None
            or not self.container.front_described
            or self.container.beat_described
        ):
            raise RuntimeError("Beat direction requires front lines")
        if self.container.input.front_id is not None:
            if self.container.selected is None:
                raise RuntimeError("Focused beat direction requires a selected front")
            # Only this front's first active beat is visible, never the shared pool.
            self.container.beat = next(
                (beat for beat in self.container.selected.beats if beat.status == "active"), None
            )
            if self.container.beat is not None:
                self.container.lines.append(f"  Local objective: {self.container.beat.objective}")
                self.container.lines.append(
                    f"  Exit condition: {self.container.beat.exit_condition}"
                )
                self.container.lines.append(
                    f"  Local resolutions: {self.container.beat.resolutions_elapsed}/"
                    f"{self.container.beat.budget_resolutions}; budget exhaustion is not success."
                )
                # Physical admission belongs to the caller. Render the public key,
                # and never infer attainment from current state or budget exhaustion.
                for condition in self.container.beat.physical_conditions:
                    attained = (
                        condition.mode == "attained"
                        and condition in self.container.beat.attained_conditions
                    )
                    self.container.lines.append(
                        f"  Physical condition: {condition.entity_key}.{condition.dimension}="
                        f"{condition.state}; mode={condition.mode}; recorded attainment={attained}"
                    )
        self.container.beat_described = True
        return self

    def materialize(self) -> tuple[str, ...]:
        if (
            not self.container.global_described
            or not self.container.front_described
            or not self.container.beat_described
        ):
            raise RuntimeError("Direction lines have not completed")
        return tuple(self.container.lines)
