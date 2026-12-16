"""The credential file `oauth.json` in this plugin's private storage space.

Plaintext grant, protected by the filesystem: the file is 0600 under a 0700 directory and is
published atomically (same-directory temporary file, fsync, rename, directory fsync). A crash
can never pair a new access token with an already-consumed refresh token. The storage space is
not served over HTTP; tokens never enter plugin config, `/config`, the browser or logs.
"""

import json
import os
import tempfile
from pathlib import Path

from backend_logic.storage.files import JsonValue

from ..contracts import OAuthError, Tokens
from .wire import number, text


def load(path: Path) -> Tokens | None:
    """None when absent or disconnected (`null`); OAuthError for anything else invalid."""
    if not path.exists():
        return None
    try:
        if path.stat().st_mode & 0o077:
            raise ValueError("insecure credential mode")
        data: JsonValue = json.loads(path.read_text(encoding="utf-8"))
        if data is None:
            return None
        if not isinstance(data, dict) or data.get("schema_version") != 1:
            raise ValueError("wrong credential version")
        return Tokens(
            text(data.get("access_token"), "access token"),
            text(data.get("refresh_token"), "refresh token"),
            number(data.get("expires_at"), "expiry", maximum=10**12),
            number(data.get("refresh_at"), "refresh time", maximum=10**12),
        )
    except OSError, ValueError, TypeError, OAuthError:
        raise OAuthError(
            "invalid_credentials", "Stored SuperGrok credentials are invalid; reconnect.", 409
        ) from None


def persist(path: Path, tokens: Tokens | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    data: JsonValue = (
        {
            "schema_version": 1,
            "access_token": tokens.access,
            "refresh_token": tokens.refresh,
            "expires_at": tokens.expires_at,
            "refresh_at": tokens.refresh_at,
        }
        if tokens is not None
        else None
    )
    # mkstemp creates the file 0600.
    descriptor, temporary = tempfile.mkstemp(prefix=".oauth-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
