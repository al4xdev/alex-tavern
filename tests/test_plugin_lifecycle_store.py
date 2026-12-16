"""Store lifecycle runs over temporary data roots: install, inspect, activate, deactivate,
uninstall, curated install/update and the inventory the Plugin Center reviews.

Each test crosses the real runs (archive admission, cache publication, pointer files,
environment rebuild with a fake wheel installer, journal) and checks what lands on disk.
"""

import json
import zipfile
from pathlib import Path

import pytest
from test_plugin_lifecycle_fakes import FakeWheels, Source, archive, catalog, pointer, spaces

from backend_logic.plugins.boot.contracts import unbooted
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.environment.contracts import EnvironmentBuildError
from backend_logic.plugins.journal.contracts import ReadInput
from backend_logic.plugins.journal.read.run import run as read_events
from backend_logic.plugins.package.contracts import Sha256Digest
from backend_logic.plugins.package.version import SemVer
from backend_logic.plugins.status.contracts import Input as StatusInput
from backend_logic.plugins.status.run import run as status
from backend_logic.plugins.store.activate.contracts import Input as ActivateInput
from backend_logic.plugins.store.activate.run import run as activate
from backend_logic.plugins.store.contracts import InstallationKey, StoreError
from backend_logic.plugins.store.curated.contracts import Input as CuratedInput
from backend_logic.plugins.store.curated.run import run as install_curated
from backend_logic.plugins.store.deactivate.run import run as deactivate
from backend_logic.plugins.store.inspect.run import run as inspect
from backend_logic.plugins.store.install.run import run as install
from backend_logic.plugins.store.uninstall.contracts import Input as UninstallInput
from backend_logic.plugins.store.uninstall.run import run as uninstall
from backend_logic.plugins.store.update.contracts import Input as UpdateInput
from backend_logic.plugins.store.update.run import run as update

ALPHA = PluginId("dev.tests.alpha")


def _roots(tmp_path: Path) -> tuple[Path, Path]:
    data_root = tmp_path / "data"
    data_root.mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    return data_root, scratch


def test_install_is_idempotent_per_archive_and_inspect_installs_nothing(tmp_path: Path) -> None:
    data_root, scratch = _roots(tmp_path)
    zip_path, sha256 = archive(Source(ALPHA, "alpha", "1.0.0"), scratch)

    inspected = inspect(zip_path)
    assert (inspected.manifest.plugin_id, inspected.sha256) == (ALPHA, sha256)
    assert not (data_root / "plugins" / "cached").exists()

    first = install(zip_path, data_root=data_root)
    second = install(zip_path, data_root=data_root)

    cached = data_root / "plugins" / "cached" / ALPHA / "1.0.0" / sha256
    assert first.created and not second.created
    assert first.installation.package.root == cached
    assert (cached / "plugin.json").is_file()
    # Installing never activates.
    assert pointer(data_root, ALPHA) is None
    events = read_events(ReadInput(plugin_id=ALPHA, limit=10), data_root=data_root).events
    assert [event.event for event in events][:1] == ["installed"]


def test_unsafe_or_invalid_archives_are_refused(tmp_path: Path) -> None:
    data_root, scratch = _roots(tmp_path)
    escaping = scratch / "escape.zip"
    with zipfile.ZipFile(escaping, "w") as handle:
        handle.writestr("../plugin.json", "{}")
    not_a_zip = scratch / "plain.zip"
    not_a_zip.write_bytes(b"not a zip")
    no_manifest = scratch / "empty.zip"
    with zipfile.ZipFile(no_manifest, "w") as handle:
        handle.writestr("readme.txt", "hello")

    for path, message in (
        (escaping, "Unsafe ZIP member"),
        (not_a_zip, "Invalid plugin ZIP"),
        (no_manifest, "plugin.json"),
        (scratch / "missing.zip", "ZIP not found"),
    ):
        with pytest.raises(StoreError, match=message):
            install(path, data_root=data_root)
    assert not (data_root / "plugins" / "cached").exists()


def test_activation_rebuilds_the_environment_first_and_deactivation_removes(
    tmp_path: Path,
) -> None:
    data_root, scratch = _roots(tmp_path)
    source = Source(ALPHA, "alpha", "1.0.0", python=("tiny-wheel==1.0",))
    install(archive(source, scratch)[0], data_root=data_root)

    failing = FakeWheels(fail=True)
    with pytest.raises(EnvironmentBuildError):
        activate(
            ActivateInput(ALPHA, None, None),
            data_root=data_root,
            spaces=spaces(data_root),
            environment=failing,
        )
    # The environment is built before any pointer is written: nothing changed.
    assert failing.calls == [("tiny-wheel==1.0",)]
    assert pointer(data_root, ALPHA) is None

    wheels = FakeWheels()
    activated = activate(
        ActivateInput(ALPHA, SemVer.parse("1.0.0"), None),
        data_root=data_root,
        spaces=spaces(data_root),
        environment=wheels,
    )
    assert wheels.calls == [("tiny-wheel==1.0",)]
    assert activated.applied.environment.changed
    assert activated.applied.environment.requirements == ("tiny-wheel==1.0",)
    stored = pointer(data_root, ALPHA)
    assert stored == {
        "plugin_id": ALPHA,
        "version": "1.0.0",
        "sha256": activated.pointer.sha256,
        "order": 0,
    }
    environment = data_root / "plugins" / "environment"
    assert (environment / "wheel-0.txt").read_text(encoding="utf-8") == "tiny-wheel==1.0"

    deactivated = deactivate(
        ALPHA, data_root=data_root, spaces=spaces(data_root), environment=wheels
    )
    assert deactivated.changed
    assert pointer(data_root, ALPHA) is None
    # The remaining (empty) set needs no wheels.
    assert deactivated.applied.environment.requirements == ()
    again = deactivate(ALPHA, data_root=data_root, spaces=spaces(data_root), environment=wheels)
    assert not again.changed


def test_activating_without_a_matching_installation_is_refused(tmp_path: Path) -> None:
    data_root, _ = _roots(tmp_path)
    with pytest.raises(StoreError, match="No installed package"):
        activate(
            ActivateInput(ALPHA, None, None),
            data_root=data_root,
            spaces=spaces(data_root),
            environment=FakeWheels(),
        )


def test_uninstall_refuses_active_and_loaded_packages(tmp_path: Path) -> None:
    data_root, scratch = _roots(tmp_path)
    old_zip, old_sha = archive(Source(ALPHA, "alpha", "1.0.0"), scratch)
    new_zip, new_sha = archive(Source(ALPHA, "alpha", "1.1.0"), scratch)
    install(old_zip, data_root=data_root)
    install(new_zip, data_root=data_root)
    activate(
        ActivateInput(ALPHA, SemVer.parse("1.1.0"), None),
        data_root=data_root,
        spaces=spaces(data_root),
        environment=FakeWheels(),
    )
    old_version = SemVer.parse("1.0.0")
    new_version = SemVer.parse("1.1.0")
    old_digest = Sha256Digest(old_sha)
    new_digest = Sha256Digest(new_sha)

    with pytest.raises(StoreError, match="is active"):
        uninstall(UninstallInput(ALPHA, new_version, new_digest, frozenset()), data_root=data_root)
    # The running process loaded the old package at boot: its files stay until restart.
    loaded = frozenset({InstallationKey(ALPHA, old_version, old_digest)})
    with pytest.raises(StoreError):
        uninstall(UninstallInput(ALPHA, old_version, old_digest, loaded), data_root=data_root)

    removed = uninstall(
        UninstallInput(ALPHA, old_version, old_digest, frozenset()), data_root=data_root
    )
    assert (removed.plugin_id, str(removed.version), removed.sha256) == (ALPHA, "1.0.0", old_sha)
    assert not (data_root / "plugins" / "cached" / ALPHA / "1.0.0").exists()
    assert (data_root / "plugins" / "cached" / ALPHA / "1.1.0" / new_sha).is_dir()
    with pytest.raises(StoreError, match="not found"):
        uninstall(UninstallInput(ALPHA, old_version, old_digest, frozenset()), data_root=data_root)


def test_inventory_states_and_curated_update(tmp_path: Path) -> None:
    data_root, scratch = _roots(tmp_path)
    beta = PluginId("dev.tests.beta")
    catalog_root = catalog(
        tmp_path / "catalog",
        [
            Source(ALPHA, "alpha", "1.1.0", permissions=("model.call",)),
            Source(beta, "beta", "2.0.0"),
        ],
    )
    install(archive(Source(ALPHA, "alpha", "1.0.0"), scratch)[0], data_root=data_root)
    activate(
        ActivateInput(ALPHA, None, None),
        data_root=data_root,
        spaces=spaces(data_root),
        environment=FakeWheels(),
    )

    def states() -> dict[str, str]:
        read = status(
            StatusInput(boot=unbooted(tmp_path), catalog_root=catalog_root), data_root=data_root
        )
        return {entry.plugin_id: entry.state for entry in read.inventory}

    assert states() == {ALPHA: "update_available", beta: "not_installed"}
    entry = status(
        StatusInput(boot=unbooted(tmp_path), catalog_root=catalog_root), data_root=data_root
    ).inventory[0]
    assert entry.curated is not None and entry.curated.diff is not None
    assert entry.curated.diff.permissions_added == ("model.call",)
    assert entry.active is not None and str(entry.active.manifest.version) == "1.0.0"

    # An update must name the exact reviewed release.
    with pytest.raises(StoreError, match="no longer in the bundled catalog"):
        update(
            UpdateInput(ALPHA, SemVer.parse("1.1.0"), Sha256Digest("0" * 64)),
            data_root=data_root,
            catalog_root=catalog_root,
            spaces=spaces(data_root),
            environment=FakeWheels(),
        )
    updated = update(
        UpdateInput(ALPHA, entry.curated.manifest.version, entry.curated.sha256),
        data_root=data_root,
        catalog_root=catalog_root,
        spaces=spaces(data_root),
        environment=FakeWheels(),
    )
    assert updated.installed is not None and updated.installed.created
    assert updated.activated.pointer.sha256 == entry.curated.sha256
    assert states() == {ALPHA: "current", beta: "not_installed"}

    # A curated install caches the bundled release under its pack digest, without activating.
    installed = install_curated(
        CuratedInput(beta, None, None), data_root=data_root, catalog_root=catalog_root
    )
    assert installed.installation.manifest.plugin_id == beta
    assert pointer(data_root, beta) is None
    assert states()[beta] == "candidate_available"
    with pytest.raises(StoreError):
        install_curated(
            CuratedInput(PluginId("dev.tests.unknown"), None, None),
            data_root=data_root,
            catalog_root=catalog_root,
        )


def test_status_reports_this_process_boot_next_to_the_persisted_inventory(
    tmp_path: Path,
) -> None:
    data_root, scratch = _roots(tmp_path)
    install(archive(Source(ALPHA, "alpha", "1.0.0"), scratch)[0], data_root=data_root)
    activate(
        ActivateInput(ALPHA, None, None),
        data_root=data_root,
        spaces=spaces(data_root),
        environment=FakeWheels(),
    )
    read = status(
        StatusInput(boot=unbooted(tmp_path), catalog_root=tmp_path / "no-catalog"),
        data_root=data_root,
    )
    # Activated after this (unbooted) process started: persisted, not loaded until restart.
    assert [entry.state for entry in read.inventory] == ["current"]
    assert read.inventory[0].active is not None
    assert read.loaded == () and dict(read.disabled_for_boot) == {}
    assert (
        json.loads(
            (data_root / "plugins" / "started" / f"{ALPHA}.json").read_text(encoding="utf-8")
        )["order"]
        == 0
    )
