from dataclasses import dataclass

from backend_logic.extensions.scope import OperationScope

from backend_logic.world.characters.contracts import ActorId

from ..cache import Entry
from ..contracts import Batch


@dataclass(repr=False)
class Container:
    input: Batch | None = None
    scope: OperationScope | None = None
    viewer: ActorId | None = None
    # Selection name -> cache digest, for every non-blank text.
    keyed: dict[str, str] | None = None
    stored: dict[str, Entry] | None = None
    # Digest -> source text still to translate, in the order they are sent.
    missing: dict[str, str] | None = None
    chunks: list[dict[str, str]] | None = None
    added: dict[str, Entry] | None = None
    saved: bool = False
