from dataclasses import dataclass

from backend_logic.plugins.inject.compose.contracts import FallbackState
from backend_logic.plugins.inject.contracts import InjectionPlan


@dataclass
class Container:
    input: InjectionPlan | None = None
    planned_names: frozenset[str] | None = None
    core_checked: bool = False
    fallback: FallbackState | None = None
