"""Default verification is offline and cannot select the owner's copied data."""

from __future__ import annotations

import atexit
import os
import socket
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

# Collection imports happen before fixtures. Choose a synthetic root first.
_collection_data = TemporaryDirectory(prefix="alex-tavern2-tests-")
os.environ["ROLEPLAY_DATA_DIR"] = _collection_data.name
atexit.register(_collection_data.cleanup)


@pytest.fixture(autouse=True)
def isolated_data_and_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROLEPLAY_DATA_DIR", str(tmp_path / "data"))

    def deny_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("Default tests must mock network/provider traffic")

    monkeypatch.setattr(socket, "create_connection", deny_network)
    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(socket.socket, "connect_ex", deny_network)
