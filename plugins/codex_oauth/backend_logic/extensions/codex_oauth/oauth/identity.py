"""OIDC ID-token verification against the issuer's published RS256 keys.

The signature, issuer, audience (the issued client), expiry, nonce and, for an existing
account, subject are verified before any grant is published. Keys are cached for an hour and
fetched again when an unknown key id appears.
"""

import secrets
from collections.abc import Awaitable, Callable

import jwt

from backend_logic.storage.files import JsonValue

from ..contracts import ISSUER, OAuthError

type FetchKeys = Callable[[], Awaitable[tuple[int, dict[str, JsonValue]]]]


class KeyCache:
    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._keys: list[JsonValue] = []
        self._fetched_at = float("-inf")

    async def verify(
        self,
        token: str,
        *,
        fetch: FetchKeys,
        client_id: str,
        nonce: str | None,
        subject: str | None = None,
    ) -> tuple[str, str | None]:
        """The verified (subject, email); OAuthError(invalid_identity) on any doubt."""
        try:
            header: dict[str, object] = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or not isinstance(kid, str):
                raise ValueError("invalid header")
            if self._clock() - self._fetched_at > 3600 or not any(
                isinstance(key, dict) and key.get("kid") == kid for key in self._keys
            ):
                status, document = await fetch()
                keys = document.get("keys")
                if status != 200 or not isinstance(keys, list):
                    raise ValueError("invalid keys")
                self._keys = keys
                self._fetched_at = self._clock()
            matching = [
                key
                for key in self._keys
                if isinstance(key, dict)
                and key.get("kid") == kid
                and key.get("kty") == "RSA"
                and key.get("use", "sig") == "sig"
                and key.get("alg", "RS256") == "RS256"
            ]
            if len(matching) != 1:
                raise ValueError("unknown key")
            public = jwt.PyJWK.from_dict(dict(matching[0]), algorithm="RS256")
            claims: dict[str, object] = jwt.decode(
                token,
                public,
                algorithms=["RS256"],
                audience=client_id,
                issuer=ISSUER,
                leeway=5,
                options={"require": ["sub", "exp", "iat", "iss", "aud"]},
            )
            sub = claims.get("sub")
            if not isinstance(sub, str) or not sub:
                raise ValueError("invalid subject")
            claimed_nonce = claims.get("nonce")
            if nonce is not None and (
                not isinstance(claimed_nonce, str)
                or not secrets.compare_digest(claimed_nonce, nonce)
            ):
                raise ValueError("nonce mismatch")
            if subject is not None and sub != subject:
                raise ValueError("identity mismatch")
            audience = claims.get("aud")
            if isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != client_id:
                raise ValueError("authorized party mismatch")
            email = claims.get("email")
            return sub, email if isinstance(email, str) else None
        except jwt.PyJWTError, ValueError, TypeError, KeyError, AttributeError:
            raise OAuthError(
                "invalid_identity", "OpenAI identity could not be verified.", 403
            ) from None
