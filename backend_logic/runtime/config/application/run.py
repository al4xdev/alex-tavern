from backend_logic.storage.files import JsonValue

from .contracts import ApplicationSettings
from .pipeline import Pipe


def run(initial: JsonValue) -> ApplicationSettings:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .require_object()
                    .admit_schema(expected=2)
                        .read_language(default="", allow_empty=True)
                            .read_compaction(min_percent=1, max_percent=100)
                                .read_auto_events(
                                    default_enabled=True, default_base=0.05,
                                    default_growth=0.12, default_max=0.85,
                                )
                                    .read_autonomy(default_limit=6, min_limit=1, max_limit=24)
                                        .read_direction(
                                            default_roteiro=False, default_alignment=False,
                                        )
                                            .materialize()
    )
    # fmt: on
