from ...contracts import Descriptor
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> Descriptor:
    """Admit one descriptor: the normalized (stripped) copy, or DescriptorError."""
    # fmt: off
    return (
        Pipe.get(initial)
            .admit_name()
            .admit_texts()
                .admit_aliases()
                .admit_keywords()
            .admit_inputs()
            .admit_result_kind()
        .materialize()
    )
    # fmt: on
