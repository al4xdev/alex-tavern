import base64
import binascii
import hashlib
from typing import Literal, Self

from ...contracts import AvatarDefinition, StoredAvatar
from ...errors import PresetValidationError
from .container import Container
from .contracts import Dimensions


def _dimensions(data: bytes) -> Dimensions | None:
    position = 12
    while position + 8 <= len(data):
        chunk_type = data[position : position + 4]
        size = int.from_bytes(data[position + 4 : position + 8], "little")
        payload = data[position + 8 : position + 8 + size]
        if len(payload) != size:
            return None
        # Source admission reads the first supported header, not decoded pixels
        # or the validity of chunks after that header.
        if chunk_type == b"VP8X" and size >= 10:
            return Dimensions(
                1 + int.from_bytes(payload[4:7], "little"),
                1 + int.from_bytes(payload[7:10], "little"),
            )
        if chunk_type == b"VP8 " and size >= 10 and payload[3:6] == b"\x9d\x01\x2a":
            return Dimensions(
                int.from_bytes(payload[6:8], "little") & 0x3FFF,
                int.from_bytes(payload[8:10], "little") & 0x3FFF,
            )
        if chunk_type == b"VP8L" and size >= 5 and payload[0] == 0x2F:
            bits = int.from_bytes(payload[1:5], "little")
            return Dimensions(1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF))
        position += 8 + size + (size % 2)
    return None


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: AvatarDefinition) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def decode_base64(self, *, validate: Literal[True]) -> Self:
        """Require input; set bytes after strict Base64 validation, else invalid_avatar."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Avatar decoding requires input")
        if initial.media_type != "image/webp":
            raise PresetValidationError("invalid_avatar", "Avatar must be a WebP image.")
        try:
            self.container.data = base64.b64decode(initial.data_base64, validate=validate)
        except (TypeError, ValueError, binascii.Error) as error:
            raise PresetValidationError(
                "invalid_avatar", "Avatar data is not valid Base64."
            ) from error
        return self

    def inspect_container(self, *, max_bytes: int) -> Self:
        """Require bytes; enforce size bound, RIFF/WEBP signature and declared container length.

        Set dimensions from supported VP8X/VP8/VP8L headers, respecting chunk sizes
        and padding. Reject unsupported/truncated data, never fabricate dimensions.
        This preserves source header admission, not a new pixel-decoding guarantee.
        """
        data = self.container.data
        if data is None:
            raise RuntimeError("Avatar inspection requires decoded bytes")
        if len(data) > max_bytes:
            raise PresetValidationError("avatar_too_large", "Processed avatar exceeds 256 KiB.")
        if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            raise PresetValidationError("invalid_avatar", "Avatar data is not a WebP image.")
        if int.from_bytes(data[4:8], "little") + 8 != len(data):
            raise PresetValidationError(
                "invalid_avatar", "Avatar WebP container length is invalid."
            )
        dimensions = _dimensions(data)
        if dimensions is None:
            raise PresetValidationError(
                "invalid_avatar", "Avatar must be exactly 256 by 256 pixels."
            )
        self.container.dimensions = dimensions
        return self

    def admit_dimensions(self, *, width: int, height: int) -> Self:
        """Require dimensions; exact agreement sets admitted=True; mismatch is invalid_avatar."""
        dimensions = self.container.dimensions
        if dimensions is None:
            raise RuntimeError("Avatar admission requires inspected dimensions")
        if dimensions.width != width or dimensions.height != height:
            raise PresetValidationError(
                "invalid_avatar", f"Avatar must be exactly {width} by {height} pixels."
            )
        self.container.admitted = True
        return self

    def fingerprint(self, *, algorithm: Literal["sha256"]) -> Self:
        """Require admitted bytes/dimensions; set SHA-256 of the actual decoded bytes."""
        if (
            self.container.admitted is None
            or self.container.data is None
            or self.container.dimensions is None
        ):
            raise RuntimeError("Avatar fingerprint requires admitted bytes and dimensions")
        self.container.sha256 = hashlib.new(algorithm, self.container.data).hexdigest()
        return self

    def materialize(self) -> StoredAvatar:
        """Require admitted data/digest; produce matching media_type, bytes, digest and size."""
        if (
            self.container.admitted is None
            or self.container.data is None
            or self.container.dimensions is None
            or self.container.sha256 is None
        ):
            raise RuntimeError("Avatar output requires admitted data and digest")
        return StoredAvatar(
            media_type="image/webp",
            data=self.container.data,
            sha256=self.container.sha256,
            size=len(self.container.data),
        )
