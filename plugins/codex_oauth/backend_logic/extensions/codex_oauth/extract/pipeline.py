from copy import deepcopy
from typing import Self

from backend_logic.llm.response.extract.contracts import (
    ExtractedResponse,
    ExtractionError,
    ProviderContent,
    UsageDocument,
)
from backend_logic.llm.transport.envelope.contracts import JsonPayload, SseEnvelope
from backend_logic.llm.transport.envelope.contracts import Output as Envelope
from backend_logic.storage.files import JsonValue

from .container import Container, FinalizedPart, Record


def _invalid() -> ExtractionError:
    # Every rejection is terminal: the source raised a provider response error that the
    # generation retry policy never retried.
    return ExtractionError("invalid_envelope")


def _identifier(value: JsonValue) -> str:
    if not isinstance(value, str) or not value:
        raise _invalid()
    return value


def _index(value: JsonValue) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _invalid()
    return value


class Pipe:
    """Codex's event-ledger contract, not a snapshot or missing-output fallback.

    `response.output_item.done` items are the source of truth; one successful
    `response.completed` is the global gate. On the observed SIWC stream the terminal
    `output` is empty although final-answer messages completed. Deltas, commentary phases and
    terminal-only snapshots are never final text; refusal, error, incomplete, truncated and
    contradictory streams fail closed.
    """

    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Envelope) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _identity(
        self, data: dict[str, JsonValue], item: dict[str, JsonValue] | None
    ) -> tuple[int | None, str | None]:
        """Bind the event's and item's index/id one-to-one across the whole stream."""
        indexes = [
            _index(source["output_index"])
            for source in (data, item or {})
            if "output_index" in source
        ]
        ids = [_identifier(data["item_id"])] if "item_id" in data else []
        if item is not None and "id" in item:
            ids.append(_identifier(item["id"]))
        if len(set(indexes)) > 1 or len(set(ids)) > 1:
            raise _invalid()
        output_index = indexes[0] if indexes else None
        item_id = ids[0] if ids else None
        index_ids, id_indexes = self.container.index_ids, self.container.id_indexes
        if output_index is not None and item_id is not None:
            if (
                index_ids.get(output_index, item_id) != item_id
                or id_indexes.get(item_id, output_index) != output_index
            ):
                raise _invalid()
            index_ids[output_index] = item_id
            id_indexes[item_id] = output_index
        if output_index is None and item_id is not None:
            output_index = id_indexes.get(item_id)
        if item_id is None and output_index is not None:
            item_id = index_ids.get(output_index)
        return output_index, item_id

    def read_events(self) -> Self:
        envelope = self.container.input
        if not isinstance(envelope, SseEnvelope):
            raise _invalid()
        response_id: str | None = None
        added_by_id: dict[str, dict[str, JsonValue]] = {}
        added_by_index: dict[int, dict[str, JsonValue]] = {}
        for event in envelope.events:
            payload = event.payload
            # A literal [DONE] is framing, never a ChatGPT event.
            if not isinstance(payload, JsonPayload) or not isinstance(payload.value, dict):
                raise _invalid()
            data = payload.value
            kind = data.get("type")
            if not isinstance(kind, str) or event.name not in ("message", kind):
                raise _invalid()
            if self.container.completed is not None:
                raise _invalid()  # nothing may follow the terminal event
            if kind in ("error", "response.failed", "response.incomplete") or kind.startswith(
                "response.refusal."
            ):
                raise _invalid()
            response = data.get("response")
            if response is not None and not isinstance(response, dict):
                raise _invalid()
            ids = [_identifier(data["response_id"])] if "response_id" in data else []
            if isinstance(response, dict) and "id" in response:
                ids.append(_identifier(response["id"]))
            for current in ids:
                if response_id is not None and current != response_id:
                    raise _invalid()
                response_id = current
            if kind == "response.completed":
                if not isinstance(response, dict):
                    raise _invalid()
                self.container.completed = response
                continue
            item = data.get("item")
            if "item" in data and not isinstance(item, dict):
                raise _invalid()
            item_object = item if isinstance(item, dict) else None
            output_index, item_id = self._identity(data, item_object)
            if "content_index" in data:
                _index(data["content_index"])
            part = data.get("part")
            if "part" in data and (not isinstance(part, dict) or part.get("type") == "refusal"):
                raise _invalid()
            if kind in ("response.output_text.done", "response.content_part.done"):
                text = (
                    data.get("text")
                    if kind == "response.output_text.done"
                    else part.get("text")
                    if isinstance(part, dict)
                    else None
                )
                if not isinstance(text, str) or "content_index" not in data:
                    raise _invalid()
                self.container.parts.append(
                    FinalizedPart(output_index, item_id, _index(data["content_index"]), text)
                )
            if kind not in ("response.output_item.added", "response.output_item.done"):
                continue  # part/text-done corroborate, never supply the item ledger
            if item_object is None or (item_id is None and output_index is None):
                raise _invalid()
            by_id = added_by_id.get(item_id) if item_id is not None else None
            by_index = added_by_index.get(output_index) if output_index is not None else None
            if kind == "response.output_item.added":
                if any(
                    previous is not None and previous != item_object
                    for previous in (by_id, by_index)
                ):
                    raise _invalid()  # conflicting added item
                if item_id is not None:
                    added_by_id[item_id] = deepcopy(item_object)
                if output_index is not None:
                    added_by_index[output_index] = deepcopy(item_object)
                continue
            previous = by_id if by_id is not None else by_index
            if previous is not None and any(
                key in previous and key in item_object and previous[key] != item_object[key]
                for key in ("id", "type", "role", "phase")
            ):
                raise _invalid()  # finalization contradicts the added item
            if any(
                (item_id is not None and record.item_id == item_id)
                or (output_index is not None and record.index == output_index)
                for record in self.container.ledger
            ):
                # Finalization is one-shot; retransmission is not part of the observed
                # contract and must not create ambiguous duplicate text.
                raise _invalid()
            self.container.ledger.append(
                Record(output_index, item_id, deepcopy(item_object), len(self.container.ledger))
            )
        return self

    def require_completion(self) -> Self:
        completed = self.container.completed
        if (
            completed is None
            or completed.get("status") != "completed"
            or completed.get("error") is not None
            or completed.get("incomplete_details") is not None
            or not self.container.ledger
        ):
            raise _invalid()
        for record in self.container.ledger:
            if record.index is None and record.item_id is not None:
                record.index = self.container.id_indexes.get(record.item_id)
        return self

    def corroborate_parts(self) -> Self:
        for part in self.container.parts:
            matches = [
                record
                for record in self.container.ledger
                if (part.item_id is not None and record.item_id == part.item_id)
                or (part.index is not None and record.index == part.index)
            ]
            if len(matches) != 1:
                raise _invalid()
            content = matches[0].item.get("content")
            if not isinstance(content, list) or part.content_index >= len(content):
                raise _invalid()
            finalized = content[part.content_index]
            if (
                not isinstance(finalized, dict)
                or finalized.get("type") != "output_text"
                or finalized.get("text") != part.text
            ):
                raise _invalid()
        return self

    def order_items(self) -> Self:
        ledger = self.container.ledger
        indexes = [record.index for record in ledger if record.index is not None]
        if len(set(indexes)) != len(indexes):
            raise _invalid()
        ordered = sorted(
            ledger,
            key=lambda record: (0, record.index) if record.index is not None else (1, record.order),
        )
        self.container.output = [record.item for record in ordered]
        return self

    def check_snapshot(self) -> Self:
        """A nonempty terminal `output` is only an integrity check, never a second source."""
        completed, output = self.container.completed, self.container.output
        if completed is None or output is None:
            raise RuntimeError("Snapshot check requires completion and ordered items")
        if "output" in completed:
            snapshot = completed["output"]
            if not isinstance(snapshot, list) or (snapshot and snapshot != output):
                raise _invalid()
        return self

    def read_text(self) -> Self:
        output = self.container.output
        if output is None:
            raise RuntimeError("ChatGPT text requires ordered items")
        texts: list[str] = []
        for item in output:
            if item.get("type") == "reasoning":
                if "status" in item and item["status"] != "completed":
                    raise _invalid()
                continue
            if (
                item.get("type") != "message"
                or item.get("role") != "assistant"
                or item.get("status") != "completed"
            ):
                raise _invalid()
            phase = item.get("phase")
            if phase is not None and (not isinstance(phase, str) or not phase):
                raise _invalid()
            content = item.get("content")
            if not isinstance(content, list):
                raise _invalid()
            item_texts: list[str] = []
            for part in content:
                text = part.get("text") if isinstance(part, dict) else None
                if (
                    not isinstance(part, dict)
                    or part.get("type") != "output_text"
                    or not isinstance(text, str)
                ):
                    raise _invalid()
                item_texts.append(text)
            # Unphased standard messages count only after the global gate; an explicit
            # nonfinal phase cannot contaminate the structured result.
            if phase in (None, "final_answer"):
                texts.extend(item_texts)
        joined = "".join(texts)
        if not joined.strip():
            raise _invalid()
        self.container.content = ProviderContent(joined)
        return self

    def read_usage(self) -> Self:
        completed = self.container.completed
        if completed is None or self.container.content is None:
            raise RuntimeError("ChatGPT usage requires extracted text")
        usage = completed.get("usage")
        self.container.usage = UsageDocument(deepcopy(usage)) if isinstance(usage, dict) else None
        self.container.usage_read = True
        return self

    def materialize(self) -> ExtractedResponse:
        if self.container.content is None or not self.container.usage_read:
            raise RuntimeError("ChatGPT extraction requires text and usage")
        # The source adapter reported no cache metrics: unavailable, never inferred.
        return ExtractedResponse(self.container.content, self.container.usage, None, None)
