from dataclasses import dataclass

from backend_logic.plugins.experiences.contracts import ExperienceId, ExperiencePlugin
from backend_logic.storage.files import JsonValue


@dataclass
class Container:
    input: JsonValue | None = None
    document: dict[str, JsonValue] | None = None
    experience_id: ExperienceId | None = None
    name: str | None = None
    description: str | None = None
    image: str | None = None
    plugins: tuple[ExperiencePlugin, ...] | None = None
