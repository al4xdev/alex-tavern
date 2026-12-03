from dataclasses import dataclass
from pathlib import Path


@dataclass
class Input:
    user_root: Path
    assets_root: Path
