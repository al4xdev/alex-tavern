from dataclasses import dataclass
from pathlib import Path

from backend_logic.storage.files import WriteReceipt

from .contracts import ExperienceId, Marker, Output, Stage


@dataclass
class Container:
    input: Path | None = None
    relative_path: str | None = None
    marker_present: bool | None = None
    stage: Stage | None = None
    completed_stage: Stage | None = None
    experience_id: ExperienceId | None = None
    marker: Marker | None = None
    receipt: WriteReceipt | None = None
    output: Output | None = None
