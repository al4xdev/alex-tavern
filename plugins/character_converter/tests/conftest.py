"""Plugin tests run offline in the compiled workspace, never on the owner's data."""

import socket
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_data_and_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROLEPLAY_DATA_DIR", str(tmp_path / "data"))

    def deny_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("plugin tests must mock network/provider traffic")

    monkeypatch.setattr(socket, "create_connection", deny_network)
    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(socket.socket, "connect_ex", deny_network)
