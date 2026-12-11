from backend_logic.plugins.inject.contracts import InjectionPlan

from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> InjectionPlan:
    """Accept plugins in order; exclude invalid targets, conflicts and their dependents."""
    return Pipe.get(initial).plan_plugins().materialize()
