from backend_logic.storage.files import FileStore

from .contracts import Announce, Input, Output, PublicationError, Write
from .pipeline import Pipe


def _silent(write: Write) -> None:
    return None


def run(initial: Input, *, store: FileStore, announce: Announce = _silent) -> Output:
    """Caller owns the session lock and the binding; no offloaded writes, retry or cleanup.

    In particular, never unlink a checkpoint after a state error: replacement may already
    have happened. Source runner._save_compaction unlinked it on any BaseException from
    save_game; that could leave a committed reference dangling with this store, so an
    unreferenced checkpoint requires explicit reconciliation instead (declared divergence).
    """
    pipe = Pipe.get(initial)
    try:
        # fmt: off
        return (
            pipe.encode()
                .publish_checkpoint(store=store, announce=announce)
                    .publish_state(store=store, announce=announce)
                        .materialize()
        )
        # fmt: on
    except Exception as error:
        raise PublicationError(pipe.report()) from error
    except BaseException as error:
        # Preserve cancellation/process-interrupt type. No receipt is promised by
        # FileStore for synchronous BaseException; NEVER interpret it as rollback.
        error.add_note(
            "Publication interrupted; effects may exist; checkpoint retained; do not replay"
        )
        raise
