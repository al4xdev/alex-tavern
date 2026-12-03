from dataclasses import dataclass

from backend_logic.roles.director.prompts.user.prefix.contracts import UserPrefix

from ..forced.contracts import ForcedProbe


@dataclass(frozen=True, repr=False)
class PrefixProbe:
    """Preserve the actual S10 product plus partial text, without adding a draft."""

    forced: ForcedProbe
    prefix: UserPrefix
