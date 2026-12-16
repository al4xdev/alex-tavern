from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.environment.contracts import Input


@dataclass
class Container:
    input: Input | None = None
    fingerprint: str | None = None
    # None until the published fingerprint was read; False also when nothing is published.
    current: bool | None = None
    staged: Path | None = None
    published: bool = False
