from collections.abc import Callable

from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.sessions.compaction.contracts import Clock
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, TurnHooks, TurnResult, TurnSinks
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    call: ModelCall,
    clock: Clock,
    new_operation_id: Callable[[], str],
    hooks: TurnHooks | None = None,
    sinks: TurnSinks | None = None,
) -> TurnResult:
    """Source `Runner.player_turn` (runner.py 869..1592), presented for the controlled
    actor (reader projection, then `hooks.output_filter`) under the session lock."""
    active_hooks = hooks or TurnHooks()
    active_sinks = sinks or TurnSinks()
    pipe = Pipe.get(initial).check_submission()
    async with locks.session(initial.session_id):
        await pipe.load_and_prepare(
            store=store,
            input_filter=active_hooks.input_filter,
            observer=active_sinks.input_observer,
            new_operation_id=new_operation_id,
        )
        await pipe.maybe_auto_compact(
            store=store,
            call=call,
            clock=clock,
            before_commit=active_hooks.compaction_before_commit,
            status_log=active_sinks.status_log,
        )
        pipe.persist_input()
        await pipe.resolve_burst(call=call, hooks=active_hooks, sinks=active_sinks)
        await pipe.publish(
            store=store,
            call=call,
            hooks=active_hooks,
            compact_log=active_sinks.compact_log,
        )
        await pipe.present(
            output_filter=active_hooks.output_filter,
            new_operation_id=new_operation_id,
        )
        return pipe.materialize()
