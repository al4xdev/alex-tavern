"""Deterministic OpenAI-compatible fake LLM for the parity harness (localhost only).

Every POST /v1/chat/completions body is appended verbatim to a JSONL log with its
arrival index and the drive step active at arrival. The answer is chosen by the
request's `response_format.json_schema.name`:

* fixtures.json maps schema name -> ordered rules `{"id", "when", "response"}`;
  the first rule whose `when` substrings all occur in the concatenated message
  contents is used.
* The scripted `response` is deep-merged over a deterministic instance
  synthesized from the request's own schema (so optional/structural fields the
  script does not care about are still valid), then validated against that
  schema with the same keyword subset the products enforce.
* Unknown schema name, no matching rule, missing schema or an invalid scripted
  response -> HTTP 500 and an `error` in the log, so divergence stays visible.

`--discover` (authoring aid only, never used by drive.py) synthesizes answers for
unknown schemas so a fresh fixture can be written from the logged schemas.

Control: POST /__step {"step": "..."} tags subsequent requests; GET /__health.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from jsonvalue import Json, JsonObject, dumps, get_object, get_str, load_object, loads


class SchemaError(ValueError):
    pass


def _types(schema: JsonObject) -> list[str]:
    raw = schema.get("type")
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, str)]
    return []


def synthesize(schema: JsonObject, path: str, *, optional: bool) -> Json:
    """Smallest deterministic value valid for the supported keyword subset.

    Nullable values become null; enums/consts take their first value; strings
    carry their JSON path so an unscripted field is recognisable in prose/state.
    """
    if "const" in schema:
        return schema["const"]
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return enum[0]
    types = _types(schema)
    if "null" in types:
        return None
    kind = types[0] if types else ("object" if "properties" in schema else "string")
    if kind == "object":
        out: JsonObject = {}
        properties = get_object(schema, "properties") or {}
        for key, child in properties.items():
            if isinstance(child, dict):
                out[key] = synthesize(child, f"{path}.{key}", optional=True)
        return out
    if kind == "array":
        items = get_object(schema, "items") or {}
        minimum = schema.get("minItems")
        count = minimum if isinstance(minimum, int) else 0
        return [synthesize(items, f"{path}[{i}]", optional=False) for i in range(count)]
    if kind == "string":
        text = f"<{path}>"
        min_length = schema.get("minLength")
        if isinstance(min_length, int) and len(text) < min_length:
            text = text + "x" * (min_length - len(text))
        return text
    if kind == "integer":
        low = schema.get("minimum")
        return int(low) if isinstance(low, (int, float)) else 0
    if kind == "number":
        low = schema.get("minimum")
        return float(low) if isinstance(low, (int, float)) else 0.0
    if kind == "boolean":
        return False
    del optional
    return None


def deep_merge(base: Json, override: Json) -> Json:
    """Objects merge key-wise; any other override value replaces the base."""
    if isinstance(base, dict) and isinstance(override, dict):
        merged: JsonObject = dict(base)
        for key, value in override.items():
            merged[key] = deep_merge(base[key], value) if key in base else value
        return merged
    return override


def _matches(value: Json, kind: str) -> bool:
    match kind:
        case "object":
            return isinstance(value, dict)
        case "array":
            return isinstance(value, list)
        case "string":
            return isinstance(value, str)
        case "null":
            return value is None
        case "boolean":
            return isinstance(value, bool)
        case "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        case "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
    return False


def validate(value: Json, schema: JsonObject, path: str) -> None:
    types = _types(schema)
    if types and not any(_matches(value, kind) for kind in types):
        raise SchemaError(f"{path}: expected {types}, got {type(value).__name__}")
    enum = schema.get("enum")
    if isinstance(enum, list) and value not in enum:
        raise SchemaError(f"{path}: {value!r} not in enum {enum!r}")
    if "const" in schema and value != schema["const"]:
        raise SchemaError(f"{path}: must equal {schema['const']!r}")
    if isinstance(value, str):
        low = schema.get("minLength")
        high = schema.get("maxLength")
        pattern = schema.get("pattern")
        if isinstance(low, int) and len(value) < low:
            raise SchemaError(f"{path}: shorter than {low}")
        if isinstance(high, int) and len(value) > high:
            raise SchemaError(f"{path}: longer than {high}")
        if isinstance(pattern, str) and re.search(pattern, value) is None:
            raise SchemaError(f"{path}: does not match {pattern!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        low_n = schema.get("minimum")
        high_n = schema.get("maximum")
        if isinstance(low_n, (int, float)) and value < low_n:
            raise SchemaError(f"{path}: below {low_n}")
        if isinstance(high_n, (int, float)) and value > high_n:
            raise SchemaError(f"{path}: above {high_n}")
    if isinstance(value, dict):
        properties = get_object(schema, "properties") or {}
        required = schema.get("required")
        if isinstance(required, list):
            missing = [key for key in required if isinstance(key, str) and key not in value]
            if missing:
                raise SchemaError(f"{path}: missing {missing}")
        additional = schema.get("additionalProperties", True)
        for key, item in value.items():
            child = properties.get(key)
            if child is None:
                if additional is False:
                    raise SchemaError(f"{path}: unexpected key {key!r}")
                child = additional if isinstance(additional, dict) else None
            if isinstance(child, dict):
                validate(item, child, f"{path}.{key}")
    if isinstance(value, list):
        low_i = schema.get("minItems")
        high_i = schema.get("maxItems")
        if isinstance(low_i, int) and len(value) < low_i:
            raise SchemaError(f"{path}: fewer than {low_i} items")
        if isinstance(high_i, int) and len(value) > high_i:
            raise SchemaError(f"{path}: more than {high_i} items")
        items = get_object(schema, "items")
        if items is not None:
            for index, item in enumerate(value):
                validate(item, items, f"{path}[{index}]")


def _schema_at(schema: JsonObject, path: str) -> JsonObject | None:
    """Walk `a.items.b` through properties/items of a request schema."""
    node: JsonObject | None = schema
    for part in path.split("."):
        if node is None:
            return None
        if part == "items":
            node = get_object(node, "items")
        else:
            node = get_object(get_object(node, "properties") or {}, part)
    return node


def expand(value: Json, schema: JsonObject, text: str) -> Json:
    """Deterministic templating, resolved from the request alone (never arrival order).

    - {"$each": "<schema path to an enum>", "item": {...}} -> one item per enum value,
      with "$value" strings replaced by that value (e.g. one perspective row per roster
      person, whatever the viewer).
    - "{{last:REGEX}}" inside a string -> group 1 of the LAST match of REGEX in the
      concatenated messages (e.g. the newest turn marker), "" if none.
    """
    if isinstance(value, dict):
        each = value.get("$each")
        if isinstance(each, str):
            node = _schema_at(schema, each)
            enum = node.get("enum") if node is not None else None
            values = [v for v in enum if isinstance(v, str)] if isinstance(enum, list) else []
            skip = value.get("$skip")
            skipped = {v for v in skip if isinstance(v, str)} if isinstance(skip, list) else set()
            item = value.get("item")
            return [expand(_substitute(item, v), schema, text) for v in values if v not in skipped]
        return {key: expand(child, schema, text) for key, child in value.items()}
    if isinstance(value, list):
        return [expand(child, schema, text) for child in value]
    if isinstance(value, str) and "{{last:" in value:

        def last(match: re.Match[str]) -> str:
            found = re.findall(match.group(1), text)
            if not found:
                return ""
            final = found[-1]
            return final if isinstance(final, str) else str(final[0])

        return re.sub(r"\{\{last:(.+?)\}\}", last, value)
    return value


def _substitute(value: Json, replacement: str) -> Json:
    if isinstance(value, str):
        return value.replace("$value", replacement)
    if isinstance(value, list):
        return [_substitute(child, replacement) for child in value]
    if isinstance(value, dict):
        return {key: _substitute(child, replacement) for key, child in value.items()}
    return value


def message_text(body: JsonObject) -> str:
    parts: list[str] = []
    messages = body.get("messages")
    if isinstance(messages, list):
        for message in messages:
            content = get_str(message, "content")
            if content is not None:
                parts.append(content)
    return "\n".join(parts)


def system_fingerprint(body: JsonObject) -> str:
    messages = body.get("messages")
    first = messages[0] if isinstance(messages, list) and messages else None
    content = get_str(first, "content") or ""
    return hashlib.sha256(content.encode()).hexdigest()[:12]


class Decision:
    def __init__(
        self, *, status: int, content: str | None, rule: str | None, error: str | None
    ) -> None:
        self.status = status
        self.content = content
        self.rule = rule
        self.error = error


def decide(body: JsonObject, fixtures: JsonObject, *, discover: bool) -> tuple[str, Decision]:
    response_format = get_object(body, "response_format")
    envelope = get_object(response_format, "json_schema") if response_format else None
    name = get_str(envelope, "name") if envelope else None
    schema = get_object(envelope, "schema") if envelope else None
    if name is None or schema is None:
        kind = get_str(response_format, "type") if response_format else None
        label = f"<no-schema:{kind}>"
        return label, Decision(status=500, content=None, rule=None, error="no json_schema")
    rules = fixtures.get(name)
    text = message_text(body)
    chosen_id: str | None = None
    scripted: Json = {}
    if isinstance(rules, list):
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            when = rule.get("when", [])
            unless = rule.get("unless", [])
            needles = [w for w in when if isinstance(w, str)] if isinstance(when, list) else []
            vetoes = [u for u in unless if isinstance(u, str)] if isinstance(unless, list) else []
            if all(n in text for n in needles) and not any(v in text for v in vetoes):
                chosen_id = get_str(rule, "id") or "?"
                scripted = rule.get("response", {})
                break
    if chosen_id is None and not discover:
        error = "unknown schema" if rules is None else "no fixture rule matched"
        return name, Decision(status=500, content=None, rule=None, error=error)
    answer = deep_merge(synthesize(schema, "$", optional=False), expand(scripted, schema, text))
    try:
        validate(answer, schema, "$")
    except SchemaError as exc:
        return name, Decision(status=500, content=None, rule=chosen_id, error=f"invalid: {exc}")
    return name, Decision(
        status=200, content=dumps(answer), rule=chosen_id or "<synth>", error=None
    )


class State:
    def __init__(
        self, *, log_path: Path, fixtures: JsonObject, discover: bool, latency: float
    ) -> None:
        self.lock = threading.Lock()
        self.index = 0
        self.step = "<startup>"
        self.log_path = log_path
        self.fixtures = fixtures
        self.discover = discover
        self.latency = latency
        self.origin = time.monotonic()


def make_handler(state: State) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            del format, args

        def _send(self, status: int, payload: Json) -> None:
            data = dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> Json:
            length = int(self.headers.get("Content-Length") or "0")
            return loads(self.rfile.read(length) or b"null")

        def do_GET(self) -> None:  # noqa: N802
            self._send(200, {"ok": True})

        def do_POST(self) -> None:  # noqa: N802
            body = self._body()
            if self.path == "/__step":
                with state.lock:
                    state.step = get_str(body, "step") or "?"
                self._send(200, {"ok": True})
                return
            if not self.path.endswith("/chat/completions") or not isinstance(body, dict):
                self._send(404, {"error": f"unexpected path {self.path}"})
                return
            name, decision = decide(body, state.fixtures, discover=state.discover)
            with state.lock:
                index = state.index
                state.index += 1
                step = state.step
                arrived = time.monotonic() - state.origin
            # Fixed latency so calls a backend issues concurrently really overlap at
            # the fake; compare.py uses [arrived_s, answered_s] overlap to tell
            # concurrent calls (arrival order free) from sequential ones (order kept).
            time.sleep(state.latency)
            answered = time.monotonic() - state.origin
            record: JsonObject = {
                "index": index,
                "step": step,
                "arrived_s": round(arrived, 4),
                "answered_s": round(answered, 4),
                "path": self.path,
                "schema_name": name,
                "system_fingerprint": system_fingerprint(body),
                "rule": decision.rule,
                "status": decision.status,
                "error": decision.error,
                "request": body,
                "response_content": decision.content,
            }
            with state.lock, state.log_path.open("a", encoding="utf-8") as handle:
                handle.write(dumps(record) + "\n")
            if decision.content is None:
                self._send(500, {"error": {"message": f"fake_llm: {name}: {decision.error}"}})
                return
            prompt_chars = len(message_text(body))
            self._send(
                200,
                {
                    "id": f"fake-{index}",
                    "object": "chat.completion",
                    "created": 0,
                    "model": get_str(body, "model") or "",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": decision.content},
                            "finish_reason": "stop",
                        }
                    ],
                    # Deterministic pseudo-usage: identical inputs give identical numbers.
                    "usage": {
                        "prompt_tokens": prompt_chars // 4,
                        "completion_tokens": len(decision.content) // 4,
                        "total_tokens": prompt_chars // 4 + len(decision.content) // 4,
                    },
                },
            )

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--discover", action="store_true")
    parser.add_argument("--latency-ms", type=int, default=60)
    args = parser.parse_args()
    port: int = args.port
    log: Path = args.log
    fixtures_path: Path = args.fixtures
    discover: bool = args.discover
    latency_ms: int = args.latency_ms
    state = State(
        log_path=log,
        fixtures=load_object(fixtures_path),
        discover=discover,
        latency=latency_ms / 1000,
    )
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    server.serve_forever()


if __name__ == "__main__":
    main()
