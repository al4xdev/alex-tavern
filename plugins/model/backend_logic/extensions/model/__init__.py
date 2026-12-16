"""Model access for plugin code (`dev.alex-tavern.model`, plugins2.md section 5).

Require this plugin (and so `dev.alex-tavern.scope`) to import it. Call
`call_json(Request(...), plugin_id=PluginId("<your id>"))` from inside a wrapper of a session
operation: the call runs through the core logical call with that operation's session id,
turn number and operation id, observed as agent `plugin:<your id>`, and journals a
`model.call` access event. Declare the `model.call` permission in your own manifest.
"""

from .call.run import run as call_json
from .contracts import ModelInputError, ModelUnavailableError, Request

__all__ = ["ModelInputError", "ModelUnavailableError", "Request", "call_json"]
