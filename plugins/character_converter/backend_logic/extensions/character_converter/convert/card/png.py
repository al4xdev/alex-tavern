"""Strict local PNG reading: only the card-carrying tEXt chunks, every CRC checked."""

import struct
import zlib

from backend_logic.commands.contracts import CommandError

from ...contracts import CardChunk

SIGNATURE = b"\x89PNG\r\n\x1a\n"


def card_chunks(data: bytes) -> dict[CardChunk, bytes]:
    """The base64 payloads of the `ccv3`/`chara` tEXt chunks of a complete PNG.

    Every chunk must fit in the file and match its CRC; the file must end exactly at IEND.
    An ordinary PNG returns an empty map (the caller explains what is missing).
    """
    if not data.startswith(SIGNATURE):
        raise CommandError("invalid_png", "The selected file is not a PNG image.")
    found: dict[CardChunk, bytes] = {}
    position = len(SIGNATURE)
    while position < len(data):
        if position + 12 > len(data):
            raise CommandError("invalid_png", "The PNG ends inside a chunk.")
        (length,) = struct.unpack(">I", data[position : position + 4])
        kind = data[position + 4 : position + 8]
        end = position + 12 + length
        if end > len(data):
            raise CommandError("invalid_png", "A PNG chunk is longer than the file.")
        payload = data[position + 8 : position + 8 + length]
        (stored,) = struct.unpack(">I", data[position + 8 + length : end])
        if stored != zlib.crc32(kind + payload) & 0xFFFFFFFF:
            raise CommandError(
                "invalid_png_crc", "The PNG is damaged: a chunk checksum does not match."
            )
        if kind == b"tEXt" and b"\0" in payload:
            keyword, encoded = payload.split(b"\0", 1)
            if keyword == b"ccv3":
                found["ccv3"] = encoded
            elif keyword == b"chara":
                found["chara"] = encoded
        if kind == b"IEND":
            if end != len(data):
                raise CommandError("invalid_png", "The PNG contains data after IEND.")
            return found
        position = end
    raise CommandError("invalid_png", "The PNG has no complete IEND chunk.")
