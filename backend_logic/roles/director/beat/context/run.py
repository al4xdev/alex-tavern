from .contracts import Input


def run(initial: Input) -> tuple[str, ...]:
    """Core context is exactly the pending-decision lines.

    The tail renders the result verbatim, in order, under `PLUGIN CONTEXT:`; an empty
    result omits the section. In the Source the `narrator.context` lines came first, then
    the decision lines, so a wrapper reproduces that position by prepending its own.
    """
    return initial.decision_lines
