"""`pack` writes the platform's deterministic archive and prints its digest."""

import os
from pathlib import Path

from test_plugin_cli_fakes import base_plugin, cli

from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.pack.run import run as pack


def test_pack_prints_the_platform_package_digest(tmp_path: Path) -> None:
    plugin = base_plugin().write(tmp_path / "base")
    archive = tmp_path / "out" / "base.zip"

    packed = cli("pack", plugin, "--out", archive)
    assert packed.returncode == 0, packed.stdout
    expected = pack(admit(plugin))
    assert packed.stdout == f"{expected.sha256}  {archive}\n"
    assert archive.read_bytes() == expected.archive

    # Same tree, same bytes: timestamps and bytecode caches never reach the digest.
    os.utime(plugin / "plugin.json", (0, 0))
    cache = plugin / "backend_logic/extensions/base/__pycache__"
    cache.mkdir()
    (cache / "x.pyc").write_bytes(b"\0")
    again = cli("pack", plugin, "--out", tmp_path / "again.zip")
    assert again.stdout.split()[0] == expected.sha256
    assert (tmp_path / "again.zip").read_bytes() == expected.archive


def test_pack_refuses_invalid_packages_and_archives_inside_them(tmp_path: Path) -> None:
    plugin = base_plugin().write(tmp_path / "base")
    inside = cli("pack", plugin, "--out", plugin / "base.zip")
    assert inside.returncode == 1
    assert "cannot be written inside the package it packs" in inside.stdout
    assert not (plugin / "base.zip").exists()

    (plugin / "notes.txt").write_text("stray", encoding="utf-8")
    invalid = cli("pack", plugin, "--out", tmp_path / "base.zip")
    assert invalid.returncode == 1
    assert "notes.txt: files outside plugin.json, injection directories" in invalid.stdout
    assert not (tmp_path / "base.zip").exists()
