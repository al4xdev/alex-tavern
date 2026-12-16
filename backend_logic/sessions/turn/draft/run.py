from .contracts import Input, InputDraft
from .pipeline import Pipe


def run(initial: Input) -> InputDraft:
    """No compaction creates the estimator probe; chosen compaction creates the actual draft.

    Both are detached from PreparedInput. Parent decides acceptance from admitted
    resolutions OR actual new text records (source runner1451), NEVER group count:
    an empty pending group alone is not acceptance. No revision/write/hook here.
    """
    # fmt: off
    return (
        Pipe.get(initial)
            .confirm_binding()
                .isolate_state()
                    .attach_input()
                        .materialize()
    )
    # fmt: on
