"""Operation scope for plugin code (`dev.alex-tavern.scope`, plugins2.md section 5).

Require this plugin to import it. `current()` describes the session operation the calling
code runs in; `Slot[T]` carries a value between your own wrappers of the same operation.
`operation.entered/loaded/published` belong to this plugin's wrappers only.
"""

from .contracts import OperationKind, OperationScope, ScopeUnavailableError, SlotEmptyError
from .operation import Slot, current, current_or_none

__all__ = [
    "OperationKind",
    "OperationScope",
    "ScopeUnavailableError",
    "Slot",
    "SlotEmptyError",
    "current",
    "current_or_none",
]
