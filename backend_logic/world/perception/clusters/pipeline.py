from typing import Self

from ...characters.contracts import ActorId, Character
from ...scene.contracts import Scene
from ...scene.hearing.contracts import Input as HearingInput
from ...scene.hearing.run import run as hearing
from .container import Container, Stage
from .contracts import Input, Output


def _can_perceive(scene: Scene, witness: ActorId, subject: ActorId) -> bool:
    return hearing(HearingInput(scene.zones, scene.positions, witness, subject))


def _perceptible_cast(
    scene: Scene, characters: dict[ActorId, Character], viewers: frozenset[ActorId] | None
) -> frozenset[ActorId]:
    present = {cid for cid in scene.present_characters if cid != "Player" and cid in characters}
    readers = present if viewers is None else viewers
    if not readers or not readers <= present:
        return frozenset()
    return frozenset(
        subject
        for subject in present
        if all(_can_perceive(scene, viewer, subject) for viewer in readers)
    )


def _visible_body_cast(
    scene: Scene, characters: dict[ActorId, Character], viewers: frozenset[ActorId] | None
) -> frozenset[ActorId]:
    candidates = _perceptible_cast(scene, characters, viewers)
    if not scene.zones:
        return candidates
    present = {cid for cid in scene.present_characters if cid != "Player" and cid in characters}
    readers = present if viewers is None else viewers
    return frozenset(
        subject
        for subject in candidates
        if all(
            viewer == subject
            or (
                scene.positions.get(subject) in scene.zones
                and scene.positions.get(viewer) == scene.positions.get(subject)
            )
            for viewer in readers
        )
    )


def _cluster_sort_key(group: list[ActorId]) -> tuple[int, ActorId]:
    return (-len(group), group[0])


def _perception_clusters(
    scene: Scene, characters: dict[ActorId, Character]
) -> tuple[tuple[ActorId, ...], ...]:
    present = [cid for cid in scene.present_characters if cid != "Player" and cid in characters]
    parent: dict[ActorId, ActorId] = {cid: cid for cid in present}

    def find(cid: ActorId) -> ActorId:
        while parent[cid] != cid:
            parent[cid] = parent[parent[cid]]
            cid = parent[cid]
        return cid

    for index, first in enumerate(present):
        for second in present[index + 1 :]:
            if _can_perceive(scene, first, second) and _can_perceive(scene, second, first):
                root_a, root_b = find(first), find(second)
                if root_a != root_b:
                    parent[root_a] = root_b

    groups: dict[ActorId, list[ActorId]] = {}
    for cid in present:
        groups.setdefault(find(cid), []).append(cid)
    ordered = sorted(groups.values(), key=_cluster_sort_key)
    return tuple(tuple(group) for group in ordered)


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
            raise RuntimeError(f"Perception-clusters step requires stage {stage}")

    def compute(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Perception clusters require input")
        self.container.output = Output(
            clusters=_perception_clusters(initial.scene, initial.characters),
            perceptible_cast=_perceptible_cast(initial.scene, initial.characters, initial.viewers),
            visible_body_cast=_visible_body_cast(
                initial.scene, initial.characters, initial.viewers
            ),
        )
        self.container.stage = "computed"
        return self

    def materialize(self) -> Output:
        self._require("computed")
        if self.container.output is None:
            raise RuntimeError("Perception clusters computation has not completed")
        return self.container.output
