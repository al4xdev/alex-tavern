import contextlib
import functools
import inspect
import traceback
from collections.abc import Awaitable
from contextvars import ContextVar
from typing import Literal, Self, TypeIs

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.inject.contracts import EventSink, WrapContractError
from backend_logic.plugins.package.contracts import ModuleName

from .container import Container
from .contracts import FallbackState, Input, RunCallable


def _is_run(value: object) -> TypeIs[RunCallable]:
    return callable(value)


def _is_awaitable(value: object) -> TypeIs[Awaitable[object]]:
    return inspect.isawaitable(value)


def _awaitable(value: object) -> Awaitable[object]:
    if not _is_awaitable(value):
        raise TypeError("an async run returned a value that is not awaitable")
    return value


def _shape(value: RunCallable) -> tuple[tuple[str, str], ...]:
    # follow_wrapped=False: a `functools.wraps(original)` wrapper must really accept the
    # original parameters, not merely advertise them through __wrapped__.
    signature = inspect.signature(value, follow_wrapped=False)
    return tuple(
        (parameter.name, parameter.kind.name) for parameter in signature.parameters.values()
    )


class _Invocation:
    """One call of a guarded layer: did the plugin reach original_run, and did it fail?"""

    def __init__(self) -> None:
        self.called = False
        self.inner_error: BaseException | None = None


async def _observe(awaitable: Awaitable[object], invocation: _Invocation) -> object:
    try:
        return await awaitable
    except BaseException as error:
        invocation.inner_error = error
        raise


def _record(
    events: EventSink,
    plugin_id: PluginId,
    target: ModuleName,
    phase: Literal["before_original", "after_original"],
    error: Exception,
) -> None:
    # Evidence is best effort here: a journal failure must neither replace the plugin's
    # error nor prevent the fallback to the original run.
    with contextlib.suppress(Exception):
        events.event(
            plugin_id,
            "crashed",
            {
                "target": target,
                "phase": phase,
                "error_type": type(error).__name__,
                "error": "".join(traceback.format_exception_only(error)).strip(),
            },
        )


def _guarded_layer(
    *,
    plugin_id: PluginId,
    target: ModuleName,
    wrap: RunCallable,
    inner: RunCallable,
    is_async: bool,
    events: EventSink,
    fallback: FallbackState,
) -> tuple[RunCallable, RunCallable]:
    """Build (candidate, guarded) for an `on_error: fallback` wrapper.

    The plugin receives a tracking `original_run`. A call counts as soon as original_run is
    invoked (for async runs: when the coroutine is created), so a wrapper that started the
    original work is never bypassed into running it a second time. Calls made outside the
    invocation's context (a raw thread) cannot be attributed and conservatively count for
    every invocation in flight.
    """
    current: ContextVar[_Invocation | None] = ContextVar(
        f"plugins.wrap.{plugin_id}.{target}", default=None
    )
    untracked = [0]

    def original_run(*args: object, **kwargs: object) -> object:
        invocation = current.get()
        if invocation is None:
            untracked[0] += 1
            return inner(*args, **kwargs)
        invocation.called = True
        if is_async:
            return _observe(_awaitable(inner(*args, **kwargs)), invocation)
        try:
            return inner(*args, **kwargs)
        except BaseException as error:
            invocation.inner_error = error
            raise

    functools.update_wrapper(original_run, inner)
    if is_async:
        inspect.markcoroutinefunction(original_run)
    candidate: object = wrap(original_run)
    if not _is_run(candidate):
        raise WrapContractError(plugin_id, target, "wrap() did not return a callable")

    def failure(error: Exception, invocation: _Invocation, untracked_before: int) -> bool:
        """Journal a plugin failure; True when the original run must not be replayed."""
        if error is invocation.inner_error:
            # The core run failed and the wrapper let it through: not a plugin crash.
            return True
        if invocation.called or untracked[0] != untracked_before:
            _record(events, plugin_id, target, "after_original", error)
            return True
        _record(events, plugin_id, target, "before_original", error)
        fallback.bypass(plugin_id)
        return False

    if is_async:

        async def guarded_async(*args: object, **kwargs: object) -> object:
            if not fallback.is_bypassed(plugin_id):
                invocation = _Invocation()
                untracked_before = untracked[0]
                token = current.set(invocation)
                try:
                    return await _awaitable(candidate(*args, **kwargs))
                except Exception as error:
                    if failure(error, invocation, untracked_before):
                        raise
                finally:
                    current.reset(token)
            return await _awaitable(inner(*args, **kwargs))

        return candidate, functools.update_wrapper(guarded_async, candidate)

    def guarded(*args: object, **kwargs: object) -> object:
        if not fallback.is_bypassed(plugin_id):
            invocation = _Invocation()
            untracked_before = untracked[0]
            token = current.set(invocation)
            try:
                return candidate(*args, **kwargs)
            except Exception as error:
                if failure(error, invocation, untracked_before):
                    raise
            finally:
                current.reset(token)
        return inner(*args, **kwargs)

    return candidate, functools.update_wrapper(guarded, candidate)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("composition requires input")
        return self.container.input

    def read_shape(self) -> Self:
        initial = self._input()
        original = initial.original
        if not _is_run(original):
            raise TypeError(f"{initial.target}.run is not callable")
        self.container.original = original
        self.container.shape = _shape(original)
        self.container.is_async = inspect.iscoroutinefunction(original)
        return self

    def compose(self, *, events: EventSink, fallback: FallbackState) -> Self:
        """Apply each wrapper to the previous layer; check every result against the original.

        `abort` wrappers are used as returned (their errors propagate like core errors);
        `fallback` wrappers are guarded. Cancellation (a BaseException) is never caught.
        """
        initial = self._input()
        shape = self.container.shape
        is_async = self.container.is_async
        if self.container.original is None or shape is None or is_async is None:
            raise RuntimeError("composition requires the original shape")
        current: RunCallable = self.container.original
        for wrapper in initial.wrappers:
            if not _is_run(wrapper.wrap):
                raise WrapContractError(wrapper.plugin_id, initial.target, "wrap is not callable")
            if wrapper.on_error == "fallback":
                candidate, layer = _guarded_layer(
                    plugin_id=wrapper.plugin_id,
                    target=initial.target,
                    wrap=wrapper.wrap,
                    inner=current,
                    is_async=is_async,
                    events=events,
                    fallback=fallback,
                )
            else:
                returned: object = wrapper.wrap(current)
                if not _is_run(returned):
                    raise WrapContractError(
                        wrapper.plugin_id, initial.target, "wrap() did not return a callable"
                    )
                candidate = layer = returned
            if inspect.iscoroutinefunction(candidate) != is_async:
                expected = "a coroutine function" if is_async else "a plain function"
                raise WrapContractError(
                    wrapper.plugin_id, initial.target, f"wrap() must return {expected}"
                )
            try:
                candidate_shape = _shape(candidate)
            except (TypeError, ValueError) as error:
                raise WrapContractError(
                    wrapper.plugin_id, initial.target, f"signature is not inspectable: {error}"
                ) from None
            if candidate_shape != shape:
                raise WrapContractError(
                    wrapper.plugin_id,
                    initial.target,
                    f"parameters {list(candidate_shape)} differ from the original {list(shape)}",
                )
            current = layer
        self.container.composed = current
        return self

    def materialize(self) -> RunCallable:
        if self.container.composed is None:
            raise RuntimeError("composition is incomplete")
        return self.container.composed
