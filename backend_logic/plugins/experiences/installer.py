"""The first-start Experience bootstrap's Installer port over the bundled catalog.

`backend_logic.runtime.bootstrap.experience` decides when to run (once, until its marker is
published) and in which order; this adapter only maps its three stages onto the lifecycle
runs: the former hub sync is the bundled Experience sync, activation is Experience
activation, and the environment is rebuilt for the persisted active set. Activation takes
effect at the next boot, like every other activation change.
"""

from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.experiences.activate.contracts import Input as ActivateInput
from backend_logic.plugins.experiences.activate.run import run as activate_experience
from backend_logic.plugins.experiences.contracts import ExperienceError, parse_experience_id
from backend_logic.plugins.experiences.sync.run import run as sync_experiences
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.store.environment.run import run as rebuild_environment


@dataclass(frozen=True, repr=False)
class CatalogInstaller:
    data_root: Path
    catalog_root: Path
    spaces: SpaceHost
    environment: WheelInstaller

    def sync_hub(self, *, force: bool) -> None:
        # The bundled catalog is local: there is no remote snapshot whose age `force` overrides.
        del force
        sync_experiences(self.catalog_root, data_root=self.data_root)

    def activate(self, experience_id: str) -> None:
        parsed = parse_experience_id(experience_id)
        if parsed is None:
            raise ExperienceError(f"Invalid Experience id: {experience_id!r}")
        activate_experience(
            ActivateInput(parsed),
            data_root=self.data_root,
            catalog_root=self.catalog_root,
            spaces=self.spaces,
            environment=self.environment,
        )

    def rebuild_environment(self) -> None:
        rebuild_environment(self.data_root, installer=self.environment)
