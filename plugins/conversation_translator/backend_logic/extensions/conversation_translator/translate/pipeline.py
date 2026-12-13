import asyncio
from typing import Self

from backend_logic.extensions.model.call import run as calling_model
from backend_logic.extensions.scope import current

from .. import cache
from ..cache import Entry
from ..contracts import CHUNK_CHARS, MAX_READ_TRANSLATIONS, PLUGIN_ID, Batch
from ..request import translation_request
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Batch) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def admit_scope(self) -> Self:
        """The running operation must have loaded its session: its viewer scopes the cache.

        The viewer is whoever the core projected this text for; it is program-only and only
        ever enters a cache digest.
        """
        scope = current()
        if scope.viewer is None or scope.turn_number is None:
            raise RuntimeError("Translation requires an operation that loaded its session")
        self.container.scope = scope
        self.container.viewer = scope.viewer
        return self

    def key(self) -> Self:
        initial, viewer = self.container.input, self.container.viewer
        if initial is None or viewer is None:
            raise RuntimeError("Translation keys require the batch and its viewer")
        self.container.keyed = {
            name: cache.digest(text, initial.source, initial.target, viewer)
            for name, text in initial.texts.items()
            if text.strip()
        }
        return self

    def load(self) -> Self:
        scope = self.container.scope
        if scope is None or self.container.keyed is None:
            raise RuntimeError("Translation cache load requires keyed texts")
        self.container.stored = cache.read(scope.session_id)
        return self

    def select_missing(self) -> Self:
        """Uncached texts, each once, ordered by its latest occurrence in the batch.

        History and state reads keep only the newest `MAX_READ_TRANSLATIONS` of them (Source
        lazy limit); every other boundary translates everything it shows.
        """
        initial, keyed, stored = self.container.input, self.container.keyed, self.container.stored
        if initial is None or keyed is None or stored is None:
            raise RuntimeError("Translation selection requires keyed texts and the cache")
        missing: dict[str, str] = {}
        for name, key in keyed.items():
            if key not in stored:
                # Repeated text ranks by its latest occurrence, not its first.
                missing.pop(key, None)
                missing[key] = initial.texts[name]
        if initial.boundary in ("history", "state") and len(missing) > MAX_READ_TRANSLATIONS:
            missing = dict(list(missing.items())[-MAX_READ_TRANSLATIONS:])
        self.container.missing = missing
        return self

    def chunk(self) -> Self:
        missing = self.container.missing
        if missing is None:
            raise RuntimeError("Translation chunking requires the missing texts")
        chunks: list[dict[str, str]] = []
        current_chunk: dict[str, str] = {}
        size = 0
        for key, text in missing.items():
            if current_chunk and size + len(text) > CHUNK_CHARS:
                chunks.append(current_chunk)
                current_chunk, size = {}, 0
            current_chunk[key] = text
            size += len(text)
        if current_chunk:
            chunks.append(current_chunk)
        self.container.chunks = chunks
        return self

    async def _translate_chunk(self, values: dict[str, str]) -> dict[str, Entry]:
        initial, scope = self.container.input, self.container.scope
        if initial is None or scope is None:
            raise RuntimeError("Chunk translation requires the batch and scope")
        slots = {f"text{index}": text for index, text in enumerate(values.values())}
        answer = await calling_model.run(
            translation_request(slots, initial.source, initial.target), plugin_id=PLUGIN_ID
        )
        if not isinstance(answer, dict) or set(answer) != set(slots):
            raise ValueError("Translation changed text keys")
        translated: dict[str, Entry] = {}
        for key, slot in zip(values, slots, strict=True):
            text = answer[slot]
            if not isinstance(text, str) or not text.strip():
                raise ValueError("Translation erased a non-empty text")
            translated[key] = Entry(
                values[key],
                text,
                initial.source,
                initial.target,
                initial.boundary,
                scope.operation_id,
                scope.turn_number,
            )
        return translated

    async def ask(self) -> Self:
        """One model call per chunk, concurrently; any failure stores nothing at all."""
        chunks = self.container.chunks
        if chunks is None:
            raise RuntimeError("Translation calls require the chunks")
        results = await asyncio.gather(
            *(self._translate_chunk(values) for values in chunks), return_exceptions=True
        )
        added: dict[str, Entry] = {}
        for result in results:
            if isinstance(result, BaseException):
                raise result
            added.update(result)
        self.container.added = added
        return self

    def save(self) -> Self:
        scope, added = self.container.scope, self.container.added
        if scope is None or added is None:
            raise RuntimeError("Translation save requires the translated chunks")
        if added:
            total = cache.merge(scope.session_id, added)
            cache.event(
                {
                    "session_id": scope.session_id,
                    "operation_id": scope.operation_id,
                    "count": len(added),
                    "total_entries": total,
                }
            )
        self.container.saved = True
        return self

    def materialize(self) -> dict[str, str]:
        """Every selected text, translated when a translation exists; same names, same
        blank/non-blank status (blank texts are never translated, translations never blank)."""
        initial, keyed, stored, added = (
            self.container.input,
            self.container.keyed,
            self.container.stored,
            self.container.added,
        )
        if initial is None or keyed is None or stored is None or added is None:
            raise RuntimeError("Translation has not been saved")
        if not self.container.saved:
            raise RuntimeError("Translation has not been saved")
        result = dict(initial.texts)
        for name, key in keyed.items():
            entry = added.get(key) or stored.get(key)
            if entry is not None:
                result[name] = entry.translated
        return result
