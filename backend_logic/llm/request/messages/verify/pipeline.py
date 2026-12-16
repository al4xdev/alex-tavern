from typing import Self

from backend_logic.storage.files import JsonValue

from ...contracts import MessageError
from ...json_snapshot import snapshot
from ..encode.run import run as encode_messages
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def declare(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Message verification requires input")
        self.container.declared = encode_messages(self.container.input.messages)
        return self

    def check(self) -> Self:
        """Require wire list of same-length objects; compare role/content PRESENCE and values.

        Equality preserves JSON scalar types (bool != number, int != float), recursively;
        object key order is irrelevant, array order is not. Validate wire JSON finiteness/
        acyclicity too. Every explicitly represented extension must be present/equal.
        Extra wire-only extension keys remain opaque/preserved, as prior Recorded verification.
        Do not restrict vendor roles/content, rebuild body, reorder or authenticate an
        archive. Mismatches fail fixed MessageError. This deliberately stricter admission
        than source unedited archives is NOT a claim about historical metadata accuracy.
        """
        initial, declared = self.container.input, self.container.declared
        if initial is None or declared is None:
            raise RuntimeError("Message verification requires declared documents")
        wire = initial.wire
        try:
            if not isinstance(wire, list) or len(wire) != len(declared):
                raise MessageError()
            for document, candidate in zip(declared, wire, strict=True):
                # Validate opaque extras too, without rewriting the caller's Recorded body.
                actual = snapshot(candidate)
                if not isinstance(actual, dict):
                    raise MessageError()
                for name in ("role", "content"):
                    if (name in document) != (name in actual):
                        raise MessageError()
                comparisons: list[tuple[JsonValue, JsonValue]] = []
                for name, expected in document.items():
                    if name not in actual:
                        raise MessageError()
                    comparisons.append((expected, actual[name]))
                while comparisons:
                    expected, observed = comparisons.pop()
                    if isinstance(expected, dict):
                        if not isinstance(observed, dict) or expected.keys() != observed.keys():
                            raise MessageError()
                        comparisons.extend(
                            (child, observed[key]) for key, child in expected.items()
                        )
                    elif isinstance(expected, list):
                        if not isinstance(observed, list) or len(expected) != len(observed):
                            raise MessageError()
                        comparisons.extend(zip(expected, observed, strict=True))
                    elif type(expected) is not type(observed) or expected != observed:
                        raise MessageError()
        except Exception:
            raise MessageError() from None
        self.container.checked = True
        return self

    def materialize(self) -> None:
        if not self.container.checked:
            raise RuntimeError("Message verification has not completed")
