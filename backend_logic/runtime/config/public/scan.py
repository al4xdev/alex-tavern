"""Literal secret scan shared by the provider fragment and the whole public document.

Decision (coordinator, owner wave): reject, never rewrite. Matching is literal and
embedded (substring) over every string value AND object key at any depth, plus exact
equality of object keys with declared secret NAMES. Coincidental public text equal to
a secret is rejected too. This is not protection from encodings (base64, splitting)
or a malicious trusted adapter; concrete codecs still need review.
"""

from backend_logic.storage.files import JsonValue


def exposes(
    value: JsonValue, *, secret_names: frozenset[str], secret_texts: frozenset[str]
) -> bool:
    if isinstance(value, str):
        return any(text in value for text in secret_texts)
    if isinstance(value, list):
        return any(
            exposes(item, secret_names=secret_names, secret_texts=secret_texts) for item in value
        )
    if isinstance(value, dict):
        for key, item in value.items():
            if key in secret_names or any(text in key for text in secret_texts):
                return True
            if exposes(item, secret_names=secret_names, secret_texts=secret_texts):
                return True
    return False
