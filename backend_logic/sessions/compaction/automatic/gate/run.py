from ..assess.contracts import Probe
from .contracts import Input, Output, Preparer, StatusLog
from .pipeline import Pipe


async def run(initial: Input, *, probe: Probe, preparer: Preparer, status_log: StatusLog) -> Output:
    """Caller owns the isolated draft with the pending input, the lock and the scoped context.

    Compaction itself is the preparer's: the gate only measures, compares and reports.
    """
    pipe = Pipe.get(initial).select_policy()
    if pipe.container.stage == "decided":
        return pipe.materialize()
    pipe.assess(probe=probe)
    if pipe.below_threshold():
        return pipe.report_not_needed(status_log=status_log).materialize()
    return (await pipe.prepare(preparer=preparer, status_log=status_log)).materialize()
