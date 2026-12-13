"""The credential file `oauth.json` in this plugin's private storage space.

Plaintext grants protected by the filesystem: 0600 file under a 0700 directory, published
atomically (same-directory temporary file, fsync, rename, directory fsync). The document keeps
the original schema_version 1 layout, so an existing account file stays readable. Tokens never
enter plugin config, `/config`, browser storage or logs.
"""

import json
import os
import tempfile
import uuid
from pathlib import Path

from backend_logic.storage.files import JsonValue

from ..contracts import ISSUER, REQUIRED_SCOPES, Accounts, Grant, Registration
from .wire import client_id, number, text


def fresh() -> Accounts:
    return Accounts(f"urn:uuid:{uuid.uuid4()}", None, {})


def load(path: Path) -> Accounts:
    """ValueError/OSError/OAuthError for an unsafe or invalid file; absent means fresh."""
    if not path.exists():
        return fresh()
    if path.stat().st_mode & 0o077 or path.parent.stat().st_mode & 0o077:
        raise ValueError("unsafe credential mode")
    data: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    return decode(data)


def decode(data: JsonValue) -> Accounts:
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("invalid storage")
    host = text(data.get("ext_agent_host_id"), "host ID")
    if not host.startswith("urn:uuid:"):
        raise ValueError("invalid host")
    uuid.UUID(host.removeprefix("urn:uuid:"))
    rows = data.get("registrations")
    active = data.get("active")
    if not isinstance(rows, dict) or (active is not None and active not in rows):
        raise ValueError("invalid registrations")
    registrations: dict[str, Registration] = {}
    for key, row in rows.items():
        if (
            not isinstance(row, dict)
            or row.get("registration_id") != key
            or row.get("issuer") != ISSUER
        ):
            raise ValueError("invalid registration")
        email = row.get("email")
        label = row.get("label")
        if (email is not None and not isinstance(email, str)) or not isinstance(label, str):
            raise ValueError("invalid registration")
        tokens = row.get("tokens")
        registrations[key] = Registration(
            key,
            client_id(row.get("client_id")),
            text(row.get("subject"), "subject"),
            email,
            label,
            None if tokens is None else _grant(tokens),
        )
    return Accounts(host, active if isinstance(active, str) else None, registrations)


def _grant(tokens: JsonValue) -> Grant:
    if not isinstance(tokens, dict):
        raise ValueError("invalid tokens")
    scopes = tokens.get("scopes")
    if not isinstance(scopes, list) or not all(isinstance(scope, str) for scope in scopes):
        raise ValueError("invalid scopes")
    granted = tuple(scope for scope in scopes if isinstance(scope, str))
    if not REQUIRED_SCOPES.issubset(granted):
        raise ValueError("invalid scopes")
    return Grant(
        text(tokens.get("access_token"), "access_token"),
        text(tokens.get("refresh_token"), "refresh_token"),
        text(tokens.get("id_token"), "id_token"),
        granted,
        number(tokens.get("expires_at"), "expires_at"),
        number(tokens.get("refresh_at"), "refresh_at"),
        number(tokens.get("earliest_refresh_at"), "earliest_refresh_at"),
    )


def encode(accounts: Accounts) -> JsonValue:
    registrations: dict[str, JsonValue] = {}
    for key, record in accounts.registrations.items():
        grant = record.grant
        tokens: JsonValue = (
            None
            if grant is None
            else {
                "access_token": grant.access_token,
                "refresh_token": grant.refresh_token,
                "id_token": grant.id_token,
                "scopes": list(grant.scopes),
                "expires_at": grant.expires_at,
                "refresh_at": grant.refresh_at,
                "earliest_refresh_at": grant.earliest_refresh_at,
            }
        )
        registrations[key] = {
            "registration_id": record.registration_id,
            "client_id": record.client_id,
            "issuer": ISSUER,
            "subject": record.subject,
            "email": record.email,
            "label": record.label,
            "tokens": tokens,
        }
    return {
        "schema_version": 1,
        "ext_agent_host_id": accounts.host_id,
        "active": accounts.active,
        "registrations": registrations,
    }


def persist(path: Path, accounts: Accounts) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    # mkstemp creates the file 0600.
    descriptor, temporary = tempfile.mkstemp(prefix=".oauth-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(encode(accounts), handle, allow_nan=False)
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
