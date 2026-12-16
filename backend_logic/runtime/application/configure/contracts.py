from dataclasses import dataclass, field
from typing import Literal

from backend_logic.storage.files import JsonValue

from ...config.update.contracts import Effects


@dataclass(frozen=True, repr=False)
class Input:
    submission: dict[str, JsonValue] = field(repr=False)


type Stage = Literal["availability", "persist", "binding", "publish", "result"]


@dataclass(frozen=True)
class Output:
    """Private receipts; not the public /config response or a rollback/retry instruction."""

    effects: Effects


class ChangeError(RuntimeError):
    def __init__(self, stage: Stage, effects: Effects | None, *, published: bool) -> None:
        super().__init__("Runtime configuration change failed; inspect private effects")
        self.stage = stage
        self.effects = effects
        self.published = published
