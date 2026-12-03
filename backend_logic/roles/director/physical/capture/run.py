from .contracts import Input, PhysicalContext
from .pipeline import Pipe


def run(initial: Input) -> PhysicalContext:
    # fmt: off
    return (
        Pipe.get(initial)
            .index_fronts()
                .select_owner()
                    .index_actors()
                        .index_entities()
                            .select_dimensions()
                                .capture_entities()
                                    .capture_bodies()
                                        .materialize()
    )
    # fmt: on
