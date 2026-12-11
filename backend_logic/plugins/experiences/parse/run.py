from backend_logic.plugins.experiences.contracts import Experience
from backend_logic.storage.files import JsonValue

from .pipeline import Pipe


def run(initial: JsonValue) -> Experience:
    """Decode an Experience document exactly; raise ExperienceError on any deviation."""
    # fmt: off
    return (
        Pipe.get(initial)
            .read_document()
                .decode_identity()
                .decode_plugins()
            .materialize()
    )
    # fmt: on
