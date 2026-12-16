"""Contract transferred from store/scenarios.list_scenarios, not its implementation."""

from dataclasses import dataclass
from pathlib import Path


@dataclass
class Input:
    """Server-owned data root; never a path supplied by an HTTP caller."""

    data_root: Path


@dataclass
class Output:
    """Sorted mutable scenario names without the JSON suffix; no document contents."""

    names: tuple[str, ...]
