from dataclasses import dataclass


@dataclass(frozen=True, repr=False)
class Input:
    """Public names admitted/projected by References, in cast order.

    This pure renderer has no canonical identities, control ownership, focus or
    session state. Construction is not admission of arbitrary names as public.
    Raw directives remain intact; only their rendered block is stripped.
    """

    present_names: tuple[str, ...]
    narrator_directives: str
