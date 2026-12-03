"""Public builtin read; no user-scenario lookup, mutation or hidden root loading."""

from backend_logic.storage.files import FileStore

from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input, *, assets: FileStore) -> Output:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .validate_name()
                    .resolve_path(directory="scenarios", suffix=".json")
                        .read_document(assets=assets)
                            .decode_definition()
                                .materialize()
    )
    # fmt: on
