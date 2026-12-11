"""The production `Installer` of the Experience bootstrap: the bundled catalog, no hub.

`sync_hub` materializes the curated Experiences under the data root (there is no remote hub
to download: it still publishes the retired plugin API); `activate` makes a stored Experience
the active set for the next boot; `rebuild_environment` rebuilds the plugin environment for
the persisted active set (already current after an activation, which builds it first).
"""

from pathlib import Path

from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.experiences.activate.contracts import Input as ActivateInput
from backend_logic.plugins.experiences.activate.run import run as activate_experience
from backend_logic.plugins.experiences.contracts import ExperienceError, parse_experience_id
from backend_logic.plugins.experiences.sync.run import run as sync_experiences
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.store.environment.run import run as rebuild_active_environment

from ..experience.contracts import ExperienceId


class CatalogInstaller:
    def __init__(
        self,
        *,
        data_root: Path,
        catalog_root: Path,
        spaces: SpaceHost,
        environment: WheelInstaller,
    ) -> None:
        self._data_root = data_root
        self._catalog_root = catalog_root
        self._spaces = spaces
        self._environment = environment

    def sync_hub(self, *, force: bool) -> None:
        # A bundled catalog is always current: there is nothing to refresh.
        del force
        sync_experiences(self._catalog_root, data_root=self._data_root)

    def activate(self, experience_id: ExperienceId) -> None:
        parsed = parse_experience_id(experience_id)
        if parsed is None:
            raise ExperienceError(f"Invalid Experience id {experience_id!r}")
        activate_experience(
            ActivateInput(experience_id=parsed),
            data_root=self._data_root,
            catalog_root=self._catalog_root,
            spaces=self._spaces,
            environment=self._environment,
        )

    def rebuild_environment(self) -> None:
        rebuild_active_environment(self._data_root, installer=self._environment)
