from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.package.contracts import AdmittedPackage, Sha256Digest


@dataclass(frozen=True)
class Input:
    """`archive` is an absolute ZIP file; `scratch` an absolute, existing, empty directory the
    caller owns and removes. Nothing outside `scratch` is written."""

    archive: Path
    scratch: Path


@dataclass(frozen=True)
class Extracted:
    """The admitted package extracted under the scratch directory, keyed by the archive."""

    package: AdmittedPackage
    sha256: Sha256Digest
