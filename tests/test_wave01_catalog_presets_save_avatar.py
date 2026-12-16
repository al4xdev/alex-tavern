"""Direct production admission of synthetic WebP headers; no pixel-decoding claim."""

import base64
import hashlib
from collections.abc import Callable

import pytest

from backend_logic.catalog.presets.contracts import AvatarDefinition
from backend_logic.catalog.presets.errors import PresetValidationError
from backend_logic.catalog.presets.save.avatar.contracts import Dimensions
from backend_logic.catalog.presets.save.avatar.pipeline import Pipe
from backend_logic.catalog.presets.save.avatar.run import run


def chunk(kind: bytes, payload: bytes) -> bytes:
    return kind + len(payload).to_bytes(4, "little") + payload + b"\x00" * (len(payload) % 2)


def webp(chunks: bytes) -> bytes:
    return b"RIFF" + (len(chunks) + 4).to_bytes(4, "little") + b"WEBP" + chunks


def extended(width: int = 256, height: int = 256) -> bytes:
    return chunk(
        b"VP8X",
        b"\x00" * 4 + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little"),
    )


def definition(data: bytes) -> AvatarDefinition:
    return AvatarDefinition("image/webp", base64.b64encode(data).decode("ascii"))


def test_all_supported_headers_produce_actual_bytes_digest_and_size() -> None:
    lossy = chunk(b"VP8 ", b"\x00" * 3 + b"\x9d\x01\x2a" + b"\x00\x81\x00\xc1")
    lossless = chunk(b"VP8L", b"\x2f" + (255 | (255 << 14)).to_bytes(4, "little"))
    for header in (extended(), lossy, lossless):
        data = webp(header)
        initial = definition(data)
        result = run(initial)
        assert result.media_type == "image/webp"
        assert result.data == data
        assert result.size == len(data)
        assert result.sha256 == hashlib.sha256(data).hexdigest()
        assert initial == definition(data)


def test_unknown_odd_chunk_is_skipped_with_padding() -> None:
    data = webp(chunk(b"JUNK", b"abc") + extended())
    assert run(definition(data)).data == data


def test_source_header_admission_does_not_validate_pixels_or_later_chunks() -> None:
    # The original returns on the first recognized dimensions, even without pixels.
    data = webp(extended() + b"VP8 " + (500).to_bytes(4, "little") + b"short")
    assert run(definition(data)).data == data
    conflicting = webp(extended(128, 256) + extended())
    with pytest.raises(PresetValidationError) as caught:
        run(definition(conflicting))
    assert caught.value.code == "invalid_avatar"


def test_exact_size_limit_and_oversized_failure_precedence() -> None:
    data = webp(extended() + chunk(b"JUNK", bytes(256 * 1024 - 38)))
    assert len(data) == 256 * 1024
    assert run(definition(data)).size == 256 * 1024
    # Size is checked before signature/header parsing, matching the source.
    with pytest.raises(PresetValidationError) as caught:
        run(definition(bytes(256 * 1024 + 1)))
    assert caught.value.code == "avatar_too_large"


def test_rejects_malformed_base64_without_assigning_decoded_data() -> None:
    valid = definition(webp(extended())).data_base64
    for encoded in ("%%%", "a", "é", valid + "\n", "Zg==="):
        pipe = Pipe.get(AvatarDefinition("image/webp", encoded))
        with pytest.raises(PresetValidationError) as caught:
            pipe.decode_base64(validate=True)
        assert caught.value.code == "invalid_avatar"
        assert pipe.container.data is None
        assert pipe.container.admitted is None


def test_rejects_invalid_signatures_lengths_chunks_and_dimensions() -> None:
    valid = webp(extended())
    malformed = (
        b"",
        b"RIFF",
        b"NOPE" + valid[4:],
        valid[:8] + b"NOPE" + valid[12:],
        valid[:4] + (len(valid) - 9).to_bytes(4, "little") + valid[8:],
        webp(b""),
        webp(b"VP8X"),
        webp(b"VP8X" + (10).to_bytes(4, "little") + bytes(9)),
        webp(chunk(b"VP8X", bytes(9))),
        webp(chunk(b"VP8 ", bytes(10))),
        webp(chunk(b"VP8L", b"\x00" + bytes(4))),
        webp(chunk(b"VP8L", b"\x2f" + bytes(3))),
        webp(chunk(b"JUNK", b"abc")),
        webp(extended(255, 256)),
        webp(extended(256, 257)),
    )
    for data in malformed:
        with pytest.raises(PresetValidationError) as caught:
            run(definition(data))
        assert caught.value.code == "invalid_avatar"


def test_valid_middle_segment_admits_then_fingerprints() -> None:
    data = webp(extended())
    pipe = Pipe()
    pipe.container.data = data
    pipe.container.dimensions = Dimensions(256, 256)
    assert pipe.admit_dimensions(width=256, height=256) is pipe
    assert pipe.fingerprint(algorithm="sha256") is pipe
    first = pipe.materialize()
    assert first.data == data
    assert first.sha256 == hashlib.sha256(data).hexdigest()
    assert pipe.materialize() == first


def test_out_of_order_stages_fail_explicitly() -> None:
    operations: tuple[Callable[[], Pipe], ...] = (
        lambda: Pipe().decode_base64(validate=True),
        lambda: Pipe().inspect_container(max_bytes=256 * 1024),
        lambda: Pipe().admit_dimensions(width=256, height=256),
        lambda: Pipe().fingerprint(algorithm="sha256"),
    )
    for operation in operations:
        with pytest.raises(RuntimeError):
            operation()
    with pytest.raises(RuntimeError):
        Pipe().materialize()
    pipe = Pipe.get(definition(webp(extended())))
    pipe.decode_base64(validate=True).inspect_container(max_bytes=256 * 1024)
    with pytest.raises(RuntimeError):
        pipe.fingerprint(algorithm="sha256")
    pipe.admit_dimensions(width=256, height=256)
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_rejected_dimensions_do_not_admit_or_fingerprint() -> None:
    pipe = Pipe.get(definition(webp(extended(256, 128))))
    pipe.decode_base64(validate=True).inspect_container(max_bytes=256 * 1024)
    assert pipe.container.dimensions == Dimensions(256, 128)
    with pytest.raises(PresetValidationError):
        pipe.admit_dimensions(width=256, height=256)
    assert pipe.container.admitted is None
    assert pipe.container.sha256 is None
    with pytest.raises(RuntimeError):
        pipe.materialize()
