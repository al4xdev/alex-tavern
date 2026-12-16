from dataclasses import dataclass

from ...contracts import PresetSummary


@dataclass
class Output:
    """Completed row lookup, including a disappeared/null record; not a skipped error."""

    summary: PresetSummary | None
