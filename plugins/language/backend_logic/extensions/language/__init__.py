"""The configured application language (`dev.alex-tavern.language`, plugins2.md section 5).

Require this plugin (and so `dev.alex-tavern.scope`) to import it. `configured()` returns the
language the runtime configuration names; it is read-only (change it through `/config`).
"""

from .configured import configured
from .contracts import LanguageUnavailableError

__all__ = ["LanguageUnavailableError", "configured"]
