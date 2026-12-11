"""The slash namespace shared by command names, aliases and input names (source grammar)."""

import re
import unicodedata

IDENTIFIER = re.compile(r"^[a-z][a-z0-9-]{0,62}[a-z0-9]$|^[a-z]$")


def namespace_token(value: str) -> str:
    """Casefolded, accent-free form under which an alias occupies the slash namespace."""
    return "".join(
        character
        for character in unicodedata.normalize("NFKD", value.casefold())
        if not unicodedata.combining(character)
    )
