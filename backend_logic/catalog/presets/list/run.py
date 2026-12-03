from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import PresetSummary
from .pipeline import Pipe


async def run(
    initial: FileStore, *, assets: FileStore, locks: LockRegistry
) -> tuple[PresetSummary, ...]:
    """List the mutable catalog plus assets; resources come from the caller, not globals."""
    pipe = Pipe.get(initial.root).discover(assets_root=assets.root)
    if pipe.container.candidates is None:
        raise RuntimeError("preset listing requires completed discovery")
    for candidate in pipe.container.candidates:
        await pipe.read_entry(candidate, store=initial, assets=assets, locks=locks)
    return pipe.materialize()
