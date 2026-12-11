from dataclasses import dataclass

from backend_logic.plugins.inject.compose.contracts import FallbackState
from backend_logic.plugins.inject.contracts import InjectionPlan


@dataclass(frozen=True)
class InstalledInjection:
    """The plan now active in this process and its process-wide fallback bypass record."""

    plan: InjectionPlan
    fallback: FallbackState
