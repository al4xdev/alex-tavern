from ..contracts import DirectorBeatProposal
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> DirectorBeatProposal:
    """Source `narrator.narrate` response decoding (agents/narrator.py), strict on keys.

    Public references become canonical ids, perception events are scoped and every index
    is rebased onto the kept events; texts are dash-normalized and redacted. Canonical
    validation against the world happens in the caller, after this run.
    """
    # fmt: off
    return (
        Pipe.get(initial)
            .check_keys()
                .decode()
                    .materialize()
    )
    # fmt: on
