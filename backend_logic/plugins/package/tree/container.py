from dataclasses import dataclass
from pathlib import PurePosixPath

from backend_logic.plugins.package.contracts import InjectionFiles

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    files: tuple[PurePosixPath, ...] | None = None
    directories: frozenset[PurePosixPath] | None = None
    injections: tuple[InjectionFiles, ...] | None = None
