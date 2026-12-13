"""OpenRouter provider (`dev.alex-tavern.openrouter`).

OpenAI-compatible chat completions at `https://openrouter.ai/api/v1`. The API key is a
declared provider secret: core config owns it (server-side, redacted on `/config`, a blank
submission keeps the stored value), and it reaches this provider only through the
resolver's admitted `TargetConfiguration`.
"""

from .definition import Extension, Provider

__all__ = ["Extension", "Provider"]
