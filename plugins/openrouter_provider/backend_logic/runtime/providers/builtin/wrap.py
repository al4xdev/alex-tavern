"""Registers OpenRouter after the providers inner layers return (plugin-seams.md, Providers)."""

from typing import Protocol

from backend_logic.extensions.openrouter import Provider as OpenRouter

from backend_logic.runtime.providers.contracts import Provider


class Run(Protocol):
    def __call__(self) -> tuple[Provider, ...]: ...


def wrap(original_run: Run) -> Run:
    def run() -> tuple[Provider, ...]:
        return (*original_run(), OpenRouter())

    return run
