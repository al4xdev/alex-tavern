"""Owned wire-JSON snapshots for message, schema-envelope and SDK ingress boundaries."""

import math

from backend_logic.storage.files import JsonValue


class JsonSnapshotError(ValueError):
    def __init__(self) -> None:
        super().__init__("Invalid finite acyclic JSON data")


def snapshot(initial: JsonValue) -> JsonValue:
    """Validate finite acyclic JSON kinds and copy without a Python recursion window.

    One memo per invocation preserves internal sharing; callers invoke per message to
    break cross-message aliases. Deep valid trees are admitted here, not certified for
    json.dumps, deepcopy or any downstream transport's depth/encoding constraints.
    This is wire data copying, not a domain serializer or remote capability check.
    """
    pending: list[tuple[JsonValue, bool]] = [(initial, False)]
    results: list[JsonValue] = []
    active: set[int] = set()
    memo: dict[int, JsonValue] = {}
    try:
        while pending:
            value, completed = pending.pop()
            if isinstance(value, (list, dict)):
                identity = id(value)
                if completed:
                    size = len(value)
                    children = results[-size:] if size else []
                    if size:
                        del results[-size:]
                    owned: JsonValue = (
                        children
                        if isinstance(value, list)
                        else dict(zip(value, children, strict=True))
                    )
                    active.remove(identity)
                    memo[identity] = owned
                    results.append(owned)
                    continue
                if identity in active:
                    raise JsonSnapshotError()
                if identity in memo:
                    results.append(memo[identity])
                    continue
                active.add(identity)
                pending.append((value, True))
                if isinstance(value, dict):
                    if any(type(key) is not str for key in value):
                        raise JsonSnapshotError()
                    pending.extend((child, False) for child in reversed(tuple(value.values())))
                else:
                    pending.extend((child, False) for child in reversed(value))
            elif (
                value is None
                or type(value) in (bool, int, str)
                or isinstance(value, float)
                and type(value) is float
                and math.isfinite(value)
            ):
                results.append(value)
            else:
                raise JsonSnapshotError()
        if len(results) != 1:
            raise JsonSnapshotError()
        return results[0]
    except Exception:
        raise JsonSnapshotError() from None
