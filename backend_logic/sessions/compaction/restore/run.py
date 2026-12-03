from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ...publish.contracts import KnownWrite, PublicationError
from .contracts import AfterCommit, ConflictResolvers, Input, NotRestored, Output, RestoreLog
from .pipeline import Pipe


def _reason(error: Exception) -> str:
    """Source returned `str(error)`. D's own ValueErrors name a rule and never a value, so
    they are kept; an OSError text carries a filesystem path, so only its type is kept."""
    if isinstance(error, ValueError):
        return str(error)
    return type(error).__name__


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    resolvers: ConflictResolvers,
    after_commit: AfterCommit,
    log: RestoreLog,
) -> Output:
    """Source `Runner.restore_last_compaction` (runner.py 3631-3745), all under the lock.

    Refusals the Source caught (KeyError, OSError, ValueError, from reading the checkpoint
    to saving the state) settle as NotRestored with the stack untouched; any other error,
    such as a resolver's RuntimeError, propagates unlogged, as in the Source.
    """
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load(store=store).select()
        if not pipe.settled:
            depth = len(pipe.container.state.compaction_stack) if pipe.container.state else 0
            try:
                pipe.read_checkpoint(store=store).restore_history().invert_plugins()
                await pipe.resolve_conflicts(resolvers=resolvers)
                if not pipe.settled:
                    pipe.stage_candidate().publish(store=store)
            except PublicationError as error:
                # A refusal ONLY when the receipt proves the state was not replaced. Published
                # (even not durable) or unknown evidence propagates: reporting "not restored"
                # for a state that is already on disk would invite a second restore.
                evidence = error.report.state
                cause = error.__cause__
                if not (
                    isinstance(evidence, KnownWrite)
                    and not evidence.receipt.published
                    and isinstance(cause, OSError)
                ):
                    raise
                # Name the OS failure itself (Source sealed S22 case 18: IsADirectoryError),
                # not the store's AtomicWriteError wrapper; never its path-bearing text.
                inner = cause.__cause__
                named = inner if isinstance(inner, OSError) else cause
                pipe.settle(NotRestored(type(named).__name__, depth))
            except (KeyError, OSError, ValueError) as error:
                pipe.settle(NotRestored(_reason(error), depth))
        pipe.record(log=log)
        if not pipe.settled:
            await pipe.after_commit(store=store, after_commit=after_commit)
        return pipe.materialize()
