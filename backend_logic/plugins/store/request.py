"""Parsing lifecycle request values (path segments, query and body strings) at ingestion.

Each parser raises StoreError naming the value, so an adapter maps every refusal the same way.
"""

import re

from backend_logic.plugins.contracts import PluginId, parse_plugin_id
from backend_logic.plugins.package.contracts import Sha256Digest
from backend_logic.plugins.package.version import SemVer, VersionError

from .contracts import StoreError

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def plugin_id(text: str) -> PluginId:
    parsed = parse_plugin_id(text)
    if parsed is None:
        raise StoreError(f"Invalid plugin id: {text!r}")
    return parsed


def version(text: str) -> SemVer:
    try:
        return SemVer.parse(text)
    except VersionError as error:
        raise StoreError(f"Invalid plugin version: {error}") from None


def sha256(text: str) -> Sha256Digest:
    if not _SHA256.fullmatch(text):
        raise StoreError("Invalid package digest: expected 64 lowercase hexadecimal characters")
    return Sha256Digest(text)
