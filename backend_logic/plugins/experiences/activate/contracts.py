from dataclasses import dataclass

from backend_logic.plugins.experiences.contracts import Experience, ExperienceId
from backend_logic.plugins.store.contracts import Applied, Installed


@dataclass(frozen=True)
class Input:
    experience_id: ExperienceId


@dataclass(frozen=True)
class ExperienceActivation:
    """`installed` are the curated packages this activation had to cache."""

    experience: Experience
    installed: tuple[Installed, ...]
    applied: Applied
