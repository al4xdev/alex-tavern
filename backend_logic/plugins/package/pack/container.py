from dataclasses import dataclass

from backend_logic.plugins.package.contracts import AdmittedPackage, Sha256Digest


@dataclass(repr=False)
class Container:
    input: AdmittedPackage | None = None
    archive: bytes | None = None
    sha256: Sha256Digest | None = None
