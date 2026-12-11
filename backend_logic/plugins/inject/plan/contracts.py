from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.package.contracts import AdmittedPackage


@dataclass(frozen=True)
class Input:
    """`core_root` holds the core applications (`backend_logic/`, `backend_frontend/`).

    `packages` are in ordering output order and have distinct ids. `loaded_modules` are
    names already imported in the process that will install the plan (empty for a pure
    projection); targets among them cannot be injected.
    """

    core_root: Path
    packages: tuple[AdmittedPackage, ...]
    loaded_modules: frozenset[str]
