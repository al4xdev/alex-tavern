from dataclasses import dataclass
from typing import Literal

from backend_logic.plugins.contracts import PluginId

PLUGIN_ID = PluginId("dev.alex-tavern.conversation-translator")

# Bumped whenever the cache key or the stored entry changes meaning; another version on
# disk is refused, never reinterpreted.
CONTRACT_VERSION = 2
# Characters per model call; independent chunks run concurrently.
CHUNK_CHARS = 12000
# History and state reads translate at most this many uncached texts per read, newest
# occurrences first; older misses stay in the source language until a later read.
MAX_READ_TRANSLATIONS = 50

# Fixed pair (Source parity): the engine runs in English, the reader writes and reads
# Portuguese. Not the configured application language.
type Language = Literal["Portuguese", "English"]

# The boundary a translation was made for; also selects the read limit.
type Boundary = Literal[
    "turn-input", "turn", "history", "state", "suggestions", "opening-suggestions"
]


@dataclass(frozen=True, repr=False)
class Batch:
    """Independent texts of one boundary, keyed by a name local to that boundary.

    Names are selection paths ("beats/0/narration"); they never reach a prompt. Blank texts
    are returned unchanged and never sent.
    """

    texts: dict[str, str]
    source: Language
    target: Language
    boundary: Boundary
