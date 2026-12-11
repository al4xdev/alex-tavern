from pathlib import Path

from backend_logic.plugins.journal.contracts import AppendInput, PluginEvent

from .pipeline import Pipe


def run(initial: AppendInput, *, data_root: Path) -> PluginEvent:
    """Append one redacted event; returns exactly what was written."""
    # fmt: off
    return (
        Pipe.get(initial)
            .redact()
                .stamp()
                    .encode()
                        .append(data_root=data_root)
            .materialize()
    )
    # fmt: on
