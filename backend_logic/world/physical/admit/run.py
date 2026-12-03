from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> None:
    """Pure; raises ValueError on the first violation. Messages omit authored values.

    Divergence: Source messages embedded entity ids/keys (`!r`); D names the rule only.
    """
    # fmt: off
    (
        Pipe.get(initial)
            .check_entities()
                .check_keys()
                    .check_actors()
                        .materialize()
    )
    # fmt: on
