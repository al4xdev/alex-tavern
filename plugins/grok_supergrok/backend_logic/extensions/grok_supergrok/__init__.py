"""Grok via SuperGrok OAuth (`grok-supergrok`), experimental.

Provider `grok_supergrok`: native xAI Responses at the fixed `https://api.x.ai/v1`, OAuth
device authorization (human consent on xAI), a server-only rotating grant in this plugin's
storage space and no API-key fallback. The provider joins the built-in providers seam; the
owner control plane (`/plugins/grok-supergrok/oauth/*`) joins the router seam. Both share
the process manager in `managers`.
"""

from .contracts import PLUGIN_ID
from .definition import Extension, Provider

__all__ = ["PLUGIN_ID", "Extension", "Provider"]
