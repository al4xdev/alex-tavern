from dataclasses import dataclass

from backend_logic.roles.director.prompts.user.tail.contracts import UserPrompt

from ..scene.contracts import SceneProbe


@dataclass(frozen=True, repr=False)
class TailProbe:
    """Preserve the actual S13 product plus the complete user text.

    `prompt` was joined from `scene.scene.lines`, the list that earlier segments extended.
    """

    scene: SceneProbe
    prompt: UserPrompt
