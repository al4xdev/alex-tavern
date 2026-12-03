from copy import deepcopy
from typing import Self

from backend_logic.storage.files import JsonValue

from ....state.extensions import PluginDocuments
from .container import Container
from .contracts import Input, Output


def _parts(pointer: str) -> list[str]:
    if not pointer.startswith("/"):
        # The pointer is authored by core, but it reaches here from a file on disk.
        raise ValueError("Invalid plugin delta pointer")
    return [part.replace("~1", "/").replace("~0", "~") for part in pointer[1:].split("/")]


def _lookup(root: dict[str, JsonValue], parts: list[str]) -> tuple[bool, JsonValue]:
    current: JsonValue = root
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _assign(root: dict[str, JsonValue], parts: list[str], exists: bool, value: JsonValue) -> None:
    if not parts or parts == [""]:
        raise ValueError("Plugin delta cannot replace the plugin_state root")
    current = root
    for part in parts[:-1]:
        child = current.get(part)
        # Source _assign: a missing or non-object step is replaced by an empty object.
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    if exists:
        current[parts[-1]] = deepcopy(value)
    else:
        current.pop(parts[-1], None)


def _same(left: JsonValue, right: JsonValue) -> bool:
    # Same strict equality the forward delta uses: 1, 1.0 and True are different JSON.
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _same(a, b) for a, b in zip(left, right, strict=True)
        )
    return type(left) is type(right) and left == right


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def invert(self) -> Self:
        """Newest delta first. A path whose current value is not the delta's `after` is a
        conflict owned by the first pointer segment (the plugin id) and is left untouched."""
        if self.container.input is None:
            raise RuntimeError("Plugin delta inversion requires input")
        merged = deepcopy(self.container.input.current.by_plugin)
        conflicts: dict[str, list[str]] = {}
        for delta in reversed(self.container.input.deltas):
            parts = _parts(delta.path)
            exists, value = _lookup(merged, parts)
            if exists != delta.after_exists or (exists and not _same(value, delta.after)):
                conflicts.setdefault(parts[0], []).append(delta.path)
                continue
            _assign(merged, parts, delta.before_exists, delta.before)
        self.container.merged = merged
        self.container.conflicts = conflicts
        return self

    def materialize(self) -> Output:
        if self.container.merged is None or self.container.conflicts is None:
            raise RuntimeError("Plugin delta has not been inverted")
        return Output(PluginDocuments(self.container.merged), self.container.conflicts)
