"""Avatar/name/record composition and owner-view type boundary; no browser-image validity claim."""

import base64
import hashlib
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

import pytest
from test_preset_read_connections import Absent, Available, Fixture, Rejected, available, prepare

from backend_logic.catalog.presets.avatar.container import Container
from backend_logic.catalog.presets.avatar.contracts import Input
from backend_logic.catalog.presets.avatar.pipeline import Pipe
from backend_logic.catalog.presets.avatar.run import run
from backend_logic.catalog.presets.contracts import AvatarReference, PresetName, StoredAvatar
from backend_logic.catalog.presets.read.run import run as read_preset


def with_header_avatar(name: PresetName, label: str, revision: int) -> Available:
    # Matches the existing source admission fixture in tests/test_commands_presets.py:183-203.
    # It exercises RIFF length/VP8X dimensions/metadata, not actual pixel decoding.
    fixture = available(name, label, revision)
    vp8x = b"\0\0\0\0" + (255).to_bytes(3, "little") + (255).to_bytes(3, "little")
    data = (
        b"RIFF"
        + (4 + 8 + len(vp8x)).to_bytes(4, "little")
        + b"WEBP"
        + b"VP8X"
        + len(vp8x).to_bytes(4, "little")
        + vp8x
    )
    digest = hashlib.sha256(data).hexdigest()
    fixture.record.avatar = StoredAvatar("image/webp", data, digest, len(data))
    document = fixture.document.value
    if not isinstance(document, dict):
        raise AssertionError("preset fixture must have an object document")
    document["avatar"] = {
        "media_type": "image/webp",
        "data_base64": base64.b64encode(data).decode("ascii"),
        "sha256": digest,
        "size": len(data),
    }
    return fixture


@dataclass
class Simulation(Container):
    materialized: bool = False


class SimulatedAvatar(Pipe):
    def __init__(self) -> None:
        self.container: Simulation = Simulation()

    # All name/source child connections stay real.
    def select_avatar(self) -> Self:
        if self.container.user_read is None:
            raise RuntimeError("avatar selection requires completed user read")
        record = self.container.user_read.record
        if record is None:
            if self.container.builtin_read is None:
                raise RuntimeError("absent user requires completed builtin read")
            record = self.container.builtin_read.record
        if record is None or record.avatar is None:
            raise FileNotFoundError("synthetic selected preset has no avatar")
        self.container.avatar = deepcopy(record.avatar)
        return self

    def materialize(self) -> StoredAvatar:
        if self.container.avatar is None:
            raise RuntimeError("avatar output requires selected image")
        self.container.materialized = True
        return self.container.avatar


@pytest.mark.parametrize(
    "outcome", ["user_avatar", "user_without_avatar", "builtin_avatar", "missing", "corrupt"]
)
async def test_avatar_lookup_follows_record_precedence_not_image_availability(
    outcome: Literal["user_avatar", "user_without_avatar", "builtin_avatar", "missing", "corrupt"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = PresetName("shared-card")
    if outcome == "user_avatar":
        user: Fixture = with_header_avatar(name, "User", 7)
    elif outcome == "user_without_avatar":
        user = available(name, "User", 7)
    elif outcome == "corrupt":
        user = Rejected("malformed_json")
    else:
        user = Absent("missing")
    builtin: Fixture = (
        Absent("null") if outcome == "missing" else with_header_avatar(name, "Builtin", 1)
    )
    case = prepare(tmp_path, monkeypatch, user, builtin)
    before_user, before_builtin = deepcopy(user), deepcopy(builtin)
    fake = SimulatedAvatar()

    def factory(value: Input) -> Pipe:
        fake.container.input = value
        return fake

    monkeypatch.setattr(Pipe, "get", staticmethod(factory))
    initial = Input(case.initial.name)
    if outcome in {"user_without_avatar", "missing", "corrupt"}:
        error = ValueError if outcome == "corrupt" else FileNotFoundError
        with pytest.raises(error):
            await run(initial, store=case.store, assets=case.assets, locks=case.locks)
        assert not fake.container.materialized
    else:
        result = await run(initial, store=case.store, assets=case.assets, locks=case.locks)
        selected = user if isinstance(user, Available) else builtin
        assert isinstance(selected, Available)
        assert result == selected.record.avatar
        assert result.sha256 == hashlib.sha256(result.data).hexdigest()
        assert result.size == len(result.data)
        assert fake.container.materialized
    assert [value.directory for value in case.inputs] == (
        ["presets", "characters"] if outcome in {"builtin_avatar", "missing"} else ["presets"]
    )
    assert user == before_user and builtin == before_builtin
    assert not case.locks.named("preset", name).locked()
    assert list(case.store.root.iterdir()) == list(case.assets.root.iterdir()) == []


async def test_owner_view_carries_reference_while_record_keeps_avatar_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = with_header_avatar(PresetName("shared-card"), "User", 7)
    before = deepcopy(source)
    case = prepare(tmp_path, monkeypatch, source, Absent("missing"))

    view = await read_preset(case.initial, store=case.store, assets=case.assets, locks=case.locks)

    image = source.record.avatar
    assert image is not None
    assert view.avatar == AvatarReference(
        source.record.preset_name, 7, "image/webp", image.sha256, image.size
    )
    assert not hasattr(view.avatar, "data")
    assert source == before
