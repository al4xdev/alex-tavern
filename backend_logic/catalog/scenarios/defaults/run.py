"""Public /scenario-defaults logic, without HTTP formatting or global resource lookup."""

from backend_logic.storage.files import FileStore

from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input, *, assets: FileStore) -> Output:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .list_names(assets_root=assets.root)
                    .select_name(preferred=initial.name)
                        .read_selected(assets=assets)
                            .materialize()
    )
    # fmt: on
