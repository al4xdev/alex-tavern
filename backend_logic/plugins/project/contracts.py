from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.inject.contracts import InjectionPlan


@dataclass(frozen=True)
class Input:
    """`workspace` is absolute and must not exist yet (or be an empty directory)."""

    plan: InjectionPlan
    workspace: Path


@dataclass(frozen=True)
class Workspace:
    """The merged tree: core applications with every planned injection applied on disk."""

    root: Path
    generated: tuple[Path, ...]
