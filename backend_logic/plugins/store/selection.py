"""Choosing among cached installations, shared by the activation runs."""

from collections.abc import Iterable
from functools import cmp_to_key

from backend_logic.plugins.boot.pointers.contracts import ActivePointer
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.package.contracts import Sha256Digest
from backend_logic.plugins.package.version import SemVer

from .contracts import Installation, StoreError


def _precedence(left: Installation, right: Installation) -> int:
    order = left.manifest.version.compare(right.manifest.version)
    if order:
        return order
    return (left.sha256 > right.sha256) - (left.sha256 < right.sha256)


def newest_first(installations: Iterable[Installation]) -> list[Installation]:
    """Version precedence, then digest, highest first (the original's order)."""
    return sorted(installations, key=cmp_to_key(_precedence), reverse=True)


def select(
    installations: Iterable[Installation],
    plugin_id: PluginId,
    *,
    version: SemVer | None,
    sha256: Sha256Digest | None,
) -> Installation:
    """The newest installation matching every given field; StoreError when none does."""
    matches = [
        item
        for item in installations
        if item.manifest.plugin_id == plugin_id
        and (version is None or str(item.manifest.version) == str(version))
        and (sha256 is None or item.sha256 == sha256)
    ]
    if not matches:
        raise StoreError(f"No installed package matches {plugin_id}")
    return newest_first(matches)[0]


def pointed(installations: Iterable[Installation], pointer: ActivePointer) -> Installation | None:
    return next((item for item in installations if item.points_to(pointer)), None)


def requirements(
    installations: Iterable[Installation], pointers: Iterable[ActivePointer]
) -> tuple[str, ...]:
    """Python requirements of an active set in pointer order; a pointer whose package is not
    cached contributes nothing (it cannot boot either)."""
    cached = tuple(installations)
    collected: list[str] = []
    for pointer in pointers:
        installation = pointed(cached, pointer)
        if installation is not None:
            collected.extend(installation.manifest.python_dependencies)
    return tuple(collected)
