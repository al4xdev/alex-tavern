from copy import deepcopy
from json import JSONDecodeError
from typing import Self

from .container import Container
from .contracts import ExtractedResponse, ExtractionError, Extractor, Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def require_provider(self, *, extractor: Extractor) -> Self:
        if self.container.input is None:
            raise RuntimeError("extraction requires input")
        if extractor.name != self.container.input.provider:
            raise ExtractionError("provider_mismatch")
        return self

    def extract(self, *, extractor: Extractor) -> Self:
        if self.container.input is None:
            raise RuntimeError("extraction requires input")
        try:
            self.container.extracted = extractor.extract(self.container.input.envelope)
        except ExtractionError:
            raise
        except JSONDecodeError:
            raise ExtractionError("json_payload") from None
        except KeyError:
            raise ExtractionError("missing_key") from None
        except Exception:
            raise ExtractionError("internal") from None
        return self

    def confirm(self) -> Self:
        if self.container.extracted is None:
            raise RuntimeError("confirmation requires extracted response")
        # Brands establish units, not nonnegative-integer constraints. Reject broken
        # adapter output; unlike unavailable metrics, it must not silently become None.
        for metric in (
            self.container.extracted.cache_hit_tokens,
            self.container.extracted.cache_miss_tokens,
        ):
            if metric is not None and (isinstance(metric, bool) or metric < 0):
                raise RuntimeError("invalid extracted cache metric")
        self.container.confirmed = True
        return self

    def materialize(self) -> ExtractedResponse:
        if self.container.confirmed is None or self.container.extracted is None:
            raise RuntimeError("extraction result requires confirmed fields")
        # Only external usage JSON is detached; no generic copying of config/resources.
        return ExtractedResponse(
            self.container.extracted.content,
            deepcopy(self.container.extracted.usage),
            self.container.extracted.cache_hit_tokens,
            self.container.extracted.cache_miss_tokens,
        )
