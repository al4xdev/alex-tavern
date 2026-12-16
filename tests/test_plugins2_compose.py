"""Wrapper composition and its runtime guard (plugins2.md section 3, failure policy).

Composition works on in-memory callables; no finder or import is involved.
"""

import asyncio
import functools
from collections.abc import Awaitable, Callable, Mapping
from typing import Protocol

import pytest

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.inject.compose.contracts import (
    FallbackState,
    Input,
    RunCallable,
    Wrapper,
)
from backend_logic.plugins.inject.compose.run import run as compose
from backend_logic.plugins.inject.contracts import WrapContractError
from backend_logic.plugins.package.contracts import ModuleName, OnError
from backend_logic.storage.files import JsonValue

type Greet = Callable[[str], str]
type Fetch = Callable[[str], Awaitable[str]]


class LoudGreet(Protocol):
    """The exact type of `core_greet`, as a plugin's wrap.py would declare it."""

    def __call__(self, name: str, *, loud: bool = False) -> str: ...


type LoudWrap = Callable[[LoudGreet], LoudGreet]


class RecordingSink:
    def __init__(self) -> None:
        self.events: list[tuple[PluginId, str, dict[str, JsonValue]]] = []

    def event(self, plugin_id: PluginId, name: str, details: Mapping[str, JsonValue]) -> None:
        self.events.append((plugin_id, name, dict(details)))


class Counter:
    def __init__(self) -> None:
        self.calls = 0


def core_greet(name: str, *, loud: bool = False) -> str:
    return name.upper() if loud else name


async def core_fetch(key: str) -> str:
    await asyncio.sleep(0)
    return f"<{key}>"


def _compose(
    original: object,
    *wrappers: tuple[str, object, OnError],
    sink: RecordingSink,
    fallback: FallbackState,
    target: str = "backend_logic.demo.greet",
) -> RunCallable:
    return compose(
        Input(
            target=ModuleName(target),
            original=original,
            wrappers=tuple(
                Wrapper(PluginId(plugin_id), wrap, on_error)
                for plugin_id, wrap, on_error in wrappers
            ),
        ),
        events=sink,
        fallback=fallback,
    )


def tagging(label: str, counter: Counter) -> LoudWrap:
    def wrap(original_run: LoudGreet) -> LoudGreet:
        def run(name: str, *, loud: bool = False) -> str:
            counter.calls += 1
            return f"{label}[{original_run(name, loud=loud)}]"

        return run

    return wrap


def test_wrappers_compose_inner_to_outer_and_keep_keyword_only_parameters() -> None:
    sink, fallback = RecordingSink(), FallbackState()
    first, second = Counter(), Counter()
    composed = _compose(
        core_greet,
        ("p.first", tagging("first", first), "abort"),
        ("p.second", tagging("second", second), "fallback"),
        sink=sink,
        fallback=fallback,
    )
    assert composed("ana", loud=True) == "second[first[ANA]]"
    assert (first.calls, second.calls) == (1, 1)
    assert sink.events == []


def failing_before(counter: Counter) -> LoudWrap:
    def wrap(original_run: LoudGreet) -> LoudGreet:
        def run(name: str, *, loud: bool = False) -> str:
            counter.calls += 1
            raise ValueError("plugin bug before original")

        return run

    return wrap


def failing_after(counter: Counter, core: Counter) -> LoudWrap:
    def wrap(original_run: LoudGreet) -> LoudGreet:
        def run(name: str, *, loud: bool = False) -> str:
            counter.calls += 1
            original_run(name, loud=loud)
            core.calls += 1
            raise ValueError("plugin bug after original")

        return run

    return wrap


def test_abort_wrapper_errors_propagate_and_the_plugin_stays_enabled() -> None:
    sink, fallback = RecordingSink(), FallbackState()
    counter = Counter()
    composed = _compose(
        core_greet, ("p.strict", failing_before(counter), "abort"), sink=sink, fallback=fallback
    )
    for _ in range(2):
        with pytest.raises(ValueError, match="before original"):
            composed("ana")
    assert counter.calls == 2
    assert sink.events == [] and fallback.bypassed() == frozenset()


def test_fallback_before_original_journals_bypasses_the_plugin_and_runs_the_original() -> None:
    sink, fallback = RecordingSink(), FallbackState()
    crashing, other_target, strict = Counter(), Counter(), Counter()
    composed = _compose(
        core_greet,
        ("p.flaky", failing_before(crashing), "fallback"),
        sink=sink,
        fallback=fallback,
    )
    elsewhere = _compose(
        core_greet,
        ("p.flaky", tagging("flaky", other_target), "fallback"),
        ("p.flaky", tagging("strict", strict), "abort"),
        sink=sink,
        fallback=fallback,
        target="backend_logic.demo.other",
    )
    assert composed("ana") == "ana"
    assert composed("bia") == "bia"
    assert crashing.calls == 1  # bypassed after the first crash
    assert fallback.bypassed() == frozenset({PluginId("p.flaky")})
    assert sink.events == [
        (
            PluginId("p.flaky"),
            "crashed",
            {
                "target": "backend_logic.demo.greet",
                "phase": "before_original",
                "error_type": "ValueError",
                "error": "ValueError: plugin bug before original",
            },
        )
    ]
    # The bypass is per plugin for the rest of the process: its fallback wrappers of other
    # targets are skipped too, but an `abort` wrapper is never silently skipped.
    assert elsewhere("ana") == "strict[ana]"
    assert (other_target.calls, strict.calls) == (0, 1)


def test_fallback_after_original_journals_and_reraises_without_replaying() -> None:
    sink, fallback = RecordingSink(), FallbackState()
    counter, core = Counter(), Counter()
    composed = _compose(
        core_greet,
        ("p.late", failing_after(counter, core), "fallback"),
        sink=sink,
        fallback=fallback,
    )
    for _ in range(2):
        with pytest.raises(ValueError, match="after original"):
            composed("ana")
    assert (counter.calls, core.calls) == (2, 2)  # never bypassed, original never replayed
    assert fallback.bypassed() == frozenset()
    assert [details["phase"] for _, _, details in sink.events] == ["after_original"] * 2


def test_core_errors_pass_through_a_fallback_wrapper_unjournaled() -> None:
    sink, fallback = RecordingSink(), FallbackState()

    def broken_core(name: str, *, loud: bool = False) -> str:
        raise LookupError("core failure")

    composed = _compose(
        broken_core, ("p.ok", tagging("ok", Counter()), "fallback"), sink=sink, fallback=fallback
    )
    with pytest.raises(LookupError, match="core failure"):
        composed("ana")
    assert sink.events == [] and fallback.bypassed() == frozenset()


def test_async_fallback_and_cancellation() -> None:
    sink, fallback = RecordingSink(), FallbackState()

    def crashing(original_run: Fetch) -> Fetch:
        async def run(key: str) -> str:
            raise ValueError("async plugin bug")

        return run

    def cancelled(original_run: Fetch) -> Fetch:
        async def run(key: str) -> str:
            raise asyncio.CancelledError

        return run

    def suffix(original_run: Fetch) -> Fetch:
        async def run(key: str) -> str:
            return f"{await original_run(key)}!"

        return run

    async def call(composed: RunCallable, key: str) -> object:
        result = composed(key)
        assert isinstance(result, Awaitable)
        return await result

    recovered = _compose(
        core_fetch,
        ("p.suffix", suffix, "abort"),
        ("p.async-flaky", crashing, "fallback"),
        sink=sink,
        fallback=fallback,
        target="backend_logic.demo.fetch",
    )
    assert asyncio.run(call(recovered, "k")) == "<k>!"
    assert fallback.bypassed() == frozenset({PluginId("p.async-flaky")})

    stopped = _compose(
        core_fetch,
        ("p.cancel", cancelled, "fallback"),
        sink=sink,
        fallback=fallback,
        target="backend_logic.demo.fetch",
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(call(stopped, "k"))
    assert PluginId("p.cancel") not in fallback.bypassed()
    assert [plugin_id for plugin_id, _, _ in sink.events] == ["p.async-flaky"]


def test_wrappers_must_preserve_signature_and_async_ness() -> None:
    sink, fallback = RecordingSink(), FallbackState()

    def drops_keyword(original_run: Greet) -> Greet:
        def run(name: str) -> str:
            return original_run(name)

        return run

    def forwards_anything(original_run: LoudGreet) -> Greet:
        @functools.wraps(original_run)
        def run(*args: str, **kwargs: bool) -> str:
            return original_run(args[0], loud=kwargs.get("loud", False))

        return run

    def goes_sync(original_run: Fetch) -> Callable[[str], str]:
        def run(key: str) -> str:
            return key

        return run

    for plugin_id, wrap, original, expected in (
        ("p.narrow", drops_keyword, core_greet, "differ from the original"),
        ("p.generic", forwards_anything, core_greet, "differ from the original"),
        ("p.sync", goes_sync, core_fetch, "must return a coroutine function"),
        ("p.none", None, core_greet, "wrap is not callable"),
    ):
        with pytest.raises(WrapContractError, match=expected) as caught:
            _compose(original, (plugin_id, wrap, "fallback"), sink=sink, fallback=fallback)
        assert caught.value.plugin_id == plugin_id
