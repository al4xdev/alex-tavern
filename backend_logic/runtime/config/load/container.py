from dataclasses import dataclass, field

from backend_logic.storage.files import FileStore

from ..contracts import Configuration
from ..defaults.contracts import DefaultCandidate
from ..save.contracts import Output as Saved
from .contracts import ReadOutcome


@dataclass
class Container:
    input: FileStore | None = None
    read: ReadOutcome | None = field(default=None, repr=False)
    configuration: Configuration | None = field(default=None, repr=False)
    defaults: DefaultCandidate | None = field(default=None, repr=False)
    created: Saved | None = field(default=None, repr=False)
