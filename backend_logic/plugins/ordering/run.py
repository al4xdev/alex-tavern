from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    """Resolve deterministic plugin load order respecting dependencies and Experience edges."""
    return Pipe.get(initial).validate_constraints().topological_sort().materialize()
