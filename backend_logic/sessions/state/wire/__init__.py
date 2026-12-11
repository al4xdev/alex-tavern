"""Schema35 record codecs: one module per record family, `decode_*` and `encode_*` pairs.

Decoders admit SHAPE only (exact keys, exact JSON types, closed vocabularies) through
`storage.wire`; cross-field domain admission (fronts, physical authority, presence,
bindings) belongs to the owning validators and runs after decoding. Encoders write every
field explicitly in the declared key order (never `asdict`) and floats as floats.
The wire keys are the Source keys except the grouped history (docs/design/session-schema.md);
the finite fixtures in tests/session_state_fakes.py are a complete schema36 document.
"""

from backend_logic.storage.files import JsonValue

type Wire = dict[str, JsonValue]
