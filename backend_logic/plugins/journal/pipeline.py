import json
from typing import Self, TypeGuard

from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import FileStore, JsonValue

from .container import Container
from .contracts import (
    JOURNAL_PATH,
    AppendInput,
    Input,
    Output,
    PluginEvent,
    PluginEventKind,
)

_EVENT_KINDS: dict[str, PluginEventKind] = {
    "loaded": "loaded",
    "setup_failed": "setup_failed",
    "crashed": "crashed",
    "disabled_for_boot": "disabled_for_boot",
    "unloaded": "unloaded",
    "input_filter_failed": "input_filter_failed",
    "output_filter_failed": "output_filter_failed",
}


def _is_string_object_dict(value: object) -> TypeGuard[dict[str, object]]:
    if not isinstance(value, dict):
        return False
    return all(isinstance(key, str) for key in value)


def _clean_detail(detail: str) -> str:
    return " ".join(detail.splitlines()).strip()[:200]


def _decode_event(raw: object) -> PluginEvent | None:
    if not _is_string_object_dict(raw):
        return None
    timestamp = raw.get("timestamp")
    plugin_id = raw.get("plugin_id")
    raw_kind = raw.get("kind")
    hook = raw.get("hook")
    error_type = raw.get("error_type")
    detail = raw.get("detail", "")

    if not isinstance(timestamp, str) or not isinstance(plugin_id, str):
        return None
    if not isinstance(raw_kind, str):
        return None
    kind = _EVENT_KINDS.get(raw_kind)
    if kind is None:
        return None
    if hook is not None and not isinstance(hook, str):
        return None
    if error_type is not None and not isinstance(error_type, str):
        return None
    if not isinstance(detail, str):
        return None

    return PluginEvent(
        timestamp=timestamp,
        plugin_id=PluginId(plugin_id),
        kind=kind,
        hook=hook,
        error_type=error_type,
        detail=detail,
    )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def execute(self, *, store: FileStore) -> Self:
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Plugin journal requires input")

        if isinstance(initial, AppendInput):
            event = initial.event
            payload: dict[str, JsonValue] = {
                "timestamp": event.timestamp,
                "plugin_id": str(event.plugin_id),
                "kind": event.kind,
                "hook": event.hook,
                "error_type": event.error_type,
                "detail": _clean_detail(event.detail),
            }
            line = json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n"
            path = store.path(JOURNAL_PATH)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line)
            self.container.events = (event,)
            self.container.stage = "done"
            return self

        path = store.path(JOURNAL_PATH)
        if not path.exists():
            self.container.events = ()
            self.container.stage = "done"
            return self

        matched: list[PluginEvent] = []
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                decoded: object = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            decoded_event = _decode_event(decoded)
            if decoded_event is None:
                continue
            if initial.plugin_id is not None and decoded_event.plugin_id != initial.plugin_id:
                continue
            matched.append(decoded_event)

        limit = max(0, initial.limit)
        self.container.events = () if limit == 0 else tuple(matched[-limit:])
        self.container.stage = "done"
        return self

    def materialize(self) -> Output:
        if self.container.stage != "done":
            raise RuntimeError("Plugin journal pipeline has not executed")
        return Output(events=self.container.events)
