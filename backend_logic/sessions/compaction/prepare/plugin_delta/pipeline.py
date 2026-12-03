import math
from copy import deepcopy
from typing import Self

from backend_logic.storage.files import JsonValue

from ...checkpoint.contracts import PluginDelta
from .container import Container
from .contracts import Input, Output


def _confirm_json(value: JsonValue) -> None:
    """Plugin documents are the one place opaque JSON is allowed; it must really be JSON.

    The Source accepted a `set` here (segment18 case 12a) and only a later write would
    have failed. Messages carry types, never values: documents belong to the plugin.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Plugin document holds a non-finite number")
        return
    if isinstance(value, list):
        for item in value:
            _confirm_json(item)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("Plugin document keys must be strings")
            _confirm_json(item)
        return
    raise TypeError(f"Plugin document holds a non-JSON {type(value).__name__}")


def _same(before: JsonValue, after: JsonValue) -> bool:
    # Python equality calls 1, 1.0 and True equal, yet they are three different JSON
    # texts, so a plain `!=` (as in the Source) would drop a real change from the delta.
    if isinstance(before, dict) and isinstance(after, dict):
        return before.keys() == after.keys() and all(
            _same(before[key], after[key]) for key in before
        )
    if isinstance(before, list) and isinstance(after, list):
        return len(before) == len(after) and all(
            _same(left, right) for left, right in zip(before, after, strict=True)
        )
    return type(before) is type(after) and before == after


def _pointer(path: tuple[str, ...]) -> str:
    return "/" + "/".join(part.replace("~", "~0").replace("/", "~1") for part in path)


def _walk(
    before: JsonValue, after: JsonValue, path: tuple[str, ...], deltas: list[PluginDelta]
) -> None:
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            child = (*path, key)
            if key not in before:
                deltas.append(PluginDelta(_pointer(child), False, None, True, deepcopy(after[key])))
            elif key not in after:
                deltas.append(
                    PluginDelta(_pointer(child), True, deepcopy(before[key]), False, None)
                )
            else:
                _walk(before[key], after[key], child, deltas)
        return
    if not _same(before, after):
        deltas.append(PluginDelta(_pointer(path), True, deepcopy(before), True, deepcopy(after)))


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def confirm_documents(self) -> Self:
        """Require input; both sides must be plain JSON before anything is compared."""
        if self.container.input is None:
            raise RuntimeError("Plugin delta requires input")
        for documents in (self.container.input.before, self.container.input.after):
            _confirm_json(documents.by_plugin)
        self.container.confirmed = True
        return self

    def diff(self) -> Self:
        """Require confirmed documents; keys visit in sorted order, replacements are leaves."""
        if self.container.input is None or not self.container.confirmed:
            raise RuntimeError("Plugin delta requires confirmed documents")
        deltas: list[PluginDelta] = []
        _walk(
            self.container.input.before.by_plugin,
            self.container.input.after.by_plugin,
            (),
            deltas,
        )
        self.container.output = deltas
        return self

    def materialize(self) -> Output:
        if self.container.output is None:
            raise RuntimeError("Plugin delta has not been computed")
        return self.container.output
