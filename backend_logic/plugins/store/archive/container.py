import zipfile
from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.package.contracts import AdmittedPackage, Sha256Digest

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    sha256: Sha256Digest | None = None
    members: tuple[zipfile.ZipInfo, ...] | None = None
    extracted: Path | None = None
    root: Path | None = None
    package: AdmittedPackage | None = None
