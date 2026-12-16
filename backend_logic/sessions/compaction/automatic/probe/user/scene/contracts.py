from dataclasses import dataclass

from backend_logic.roles.director.prompts.user.scene.contracts import UserScene

from ..history.contracts import HistoryProbe


@dataclass(frozen=True, repr=False)
class SceneProbe:
    """Preserve the actual S12 product plus extended scene/physical/mood lines."""

    history: HistoryProbe
    scene: UserScene
