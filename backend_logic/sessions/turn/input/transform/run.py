from ..contracts import InputTexts


async def run(initial: InputTexts) -> InputTexts:
    """Core resolves the texts exactly as submitted.

    `resolve` calls this after the raw input is observed and before the effective input
    is computed, so any change shows as transformed fields and in the effective log. A
    wrapper must keep each field's empty/nonempty status: routing, audience and records
    were decided from the submitted texts. Any exception becomes the turn's input
    BoundaryError before commit (resolve owns that mapping).
    """
    return initial
