"""Codex via ChatGPT OAuth (`codex-oauth`), experimental.

Provider `codex_oauth`: the public `https://api.openai.com/v1/responses` with `store: false`
and `stream: true`, the official Sign in with ChatGPT flow (human consent on OpenAI, loopback
callback on the backend host), server-only rotating grants in this plugin's storage space and
no API-key fallback. The provider joins the built-in providers seam; the owner control plane
(`/plugins/codex-oauth/oauth/*`) joins the router seam. Both share the manager in `managers`.
"""

from .contracts import PLUGIN_ID
from .definition import Extension, Provider

__all__ = ["PLUGIN_ID", "Extension", "Provider"]
