class SchemaEnvelopeError(ValueError):
    def __init__(self) -> None:
        super().__init__("Invalid provider JSON-schema envelope")
