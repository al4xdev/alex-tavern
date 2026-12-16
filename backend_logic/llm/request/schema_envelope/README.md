# Native schema envelope and local definition

`decode/run.py` admits the complete external SDK/provider envelope, invokes the existing inner-definition decoder, then classifies it. Exactly ordered `name,schema` with a string name produces the actual precise `JsonSchema`. Every other valid form becomes `JsonSchemaEnvelope(definition, fields)` with ordered `SchemaNameField`, `SchemaStrictField`, `SchemaExtensionField` and one `SchemaDefinitionSlot`.

The slot contains no second schema value. The admitted definition is the sole semantic authority. Name and strict preserve missing/null/nonstring JSON, and outer extensions remain opaque provider wire data, not hidden core records. Outer strict is not a local constraint; inner strict remains an unsupported keyword. No default name/strict, coercion, remote capability or narrative privacy is inferred.

`encode/run.py` invokes the actual inner encoder and assembles a detached complete `SchemaEnvelopeDocument`. Unique keys, exactly one schema slot and reserved-key exclusion on extension records are checked. The existing inner `Definition.keyword_order` already preserves its own ordering/null/presence; this unit does not replace that codec. Shared `request/json_snapshot.py` serves messages, envelopes and SDK metadata, without an arbitrary depth gate or promise that downstream deepcopy/HTTP accepts every admitted depth.

The `AdapterInput.schema_envelope` port now carries the complete serialization; its old definition-only field is removed, not aliased. Llama forwards it intact. DeepSeek uses only `schema` for its source fallback instruction and emits wire json_object; local validation and private evidence keep the original semantic response. Neither provider invents or drops caller-supplied outer flags. This is distinct from `PreparedRequest.envelope`, which still means HTTP JSON/SSE.

Schema semantics remain any_json, unlike JsonObject's object-only mode. Source SDK requires outer object plus inner object, but not a name or strict value. Its natural owned callers currently use named object schemas; absent/null/native flag cases are capabilities of the open source boundary, not observed natural usage or proof of provider support.

Private evidence has a separate `SchemaEnvelopeEvidence` alternative, including sanitized native metadata even when DeepSeek's body no longer carries it. Its document is not re-admitted schema authority, replay provenance or public data. All outer metadata keys and values participate in existing secret sanitization; raw caller/request/response values are unchanged.

Llama's former string-name verifier guard was an invented restriction and is removed. Object-valued schema remains the SDK-shaped guard. Recorded requests still skip adaptation/encoding and retain other explicit stronger verification; DeepSeek's native-schema Recorded rejection has not been silently redefined as source behavior or broadened in this unit.
