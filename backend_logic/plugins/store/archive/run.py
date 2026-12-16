from .contracts import Extracted, Input
from .pipeline import Pipe


def run(initial: Input) -> Extracted:
    """Hash, check, extract and admit one plugin ZIP inside `initial.scratch`.

    Raises StoreError for anything the store must refuse (unreadable or unsafe archive,
    package that does not admit); the scratch directory may then hold partial files.
    """
    # fmt: off
    return (
        Pipe.get(initial)
            .digest()
            .list_members()
                .extract()
                    .locate_root()
                        .admit()
            .materialize()
    )
    # fmt: on
