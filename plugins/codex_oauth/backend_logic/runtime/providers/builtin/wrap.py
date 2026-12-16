"""Registers Codex after the inner layers' providers (plugin-seams.md, Providers)."""

from typing import Protocol

from backend_logic.extensions.codex_oauth import Provider as Codex

from backend_logic.runtime.providers.contracts import Provider


class Run(Protocol):
    def __call__(self) -> tuple[Provider, ...]: ...


def wrap(original_run: Run) -> Run:
    def run() -> tuple[Provider, ...]:
        # Construction does no I/O: the grant is loaded at the first resolution.
        return (*original_run(), Codex())

    return run
