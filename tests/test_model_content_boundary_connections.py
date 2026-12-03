"""Coordinator boundary check: narrowing must not add a shallower recursive parser."""

import json

from backend_logic.llm.request.contracts import JsonObject
from backend_logic.llm.response.extract.contracts import ProviderContent
from backend_logic.llm.response.parse.contracts import Input
from backend_logic.llm.response.parse.pipeline import Pipe


def test_finite_narrowing_does_not_reduce_successful_decoder_depth() -> None:
    # Valid mid-pipeline fixture, not a promise about later schema/copy recursion.
    raw = '{"nested":' + "[" * 600 + "0" + "]" * 600 + "}"
    decoded_at_library_boundary: object = json.loads(raw)
    assert decoded_at_library_boundary is not None
    pipe = Pipe.get(Input(ProviderContent(raw), JsonObject())).decode_content()
    assert pipe.container.decoded is not None and pipe.container.output is None
