"""Experience lifecycle over temporary data roots: bundled sync, save, list, activation as a
whole active set, and the first-start bootstrap through the catalog installer."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_plugin_lifecycle_fakes import (
    FakeWheels,
    Source,
    archive,
    catalog,
    experience,
    pointer,
    spaces,
)

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.experiences.activate.contracts import Input as ActivateInput
from backend_logic.plugins.experiences.activate.run import run as activate_experience
from backend_logic.plugins.experiences.contracts import ExperienceError, ExperienceId
from backend_logic.plugins.experiences.installer import CatalogInstaller
from backend_logic.plugins.experiences.list.run import run as list_experiences
from backend_logic.plugins.experiences.save.contracts import Input as SaveInput
from backend_logic.plugins.experiences.save.run import run as save_experience
from backend_logic.plugins.experiences.sync.run import run as sync_experiences
from backend_logic.plugins.store.activate.contracts import Input as StoreActivateInput
from backend_logic.plugins.store.activate.run import run as activate_plugin
from backend_logic.plugins.store.install.run import run as install
from backend_logic.runtime.bootstrap.experience.contracts import Applied, Deferred, Failure
from backend_logic.runtime.bootstrap.experience.run import run as bootstrap
from backend_logic.storage.files import FileStore

CONVERTER = PluginId("dev.tests.converter")
THEME = PluginId("dev.tests.theme")
OTHER = PluginId("dev.tests.other")


def _data_root(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    root.mkdir()
    return root


def _catalog(tmp_path: Path) -> Path:
    return catalog(
        tmp_path / "catalog",
        [
            Source(CONVERTER, "converter", "2.0.0", python=("convert-lib>=1",)),
            Source(THEME, "theme", "1.0.0", backend=False, frontend=True),
        ],
        [
            experience(
                "before_the_war",
                [(CONVERTER, None, {"strict": True}), (THEME, "1.0.0", {})],
            ),
            experience("unavailable", [(PluginId("dev.tests.missing"), None, {})]),
        ],
    )


def test_sync_materializes_curated_experiences_and_their_images(tmp_path: Path) -> None:
    data_root = _data_root(tmp_path)
    catalog_root = _catalog(tmp_path)
    save_experience(SaveInput("mine", experience("mine", [(OTHER, None, {})])), data_root=data_root)

    assert sync_experiences(catalog_root, data_root=data_root) == (
        ExperienceId("before_the_war"),
        ExperienceId("unavailable"),
    )
    listed = {item.experience_id: item for item in list_experiences(data_root)}
    assert set(listed) == {"before_the_war", "mine", "unavailable"}
    # The bundled relative image becomes the served asset URL; the bytes are copied.
    assert listed[ExperienceId("before_the_war")].image == "/experiences/assets/card.svg"
    assert (data_root / "experiences" / "assets" / "card.svg").read_text() == "<svg/>"
    # A user Experience keeps its own image string.
    assert listed[ExperienceId("mine")].image == "assets/card.svg"


def test_save_refuses_a_mismatched_id_and_listing_skips_invalid_documents(
    tmp_path: Path,
) -> None:
    data_root = _data_root(tmp_path)
    with pytest.raises(ExperienceError, match="must match"):
        save_experience(SaveInput("other", experience("mine", [])), data_root=data_root)
    broken = experience("broken", [])
    broken["unexpected"] = True
    with pytest.raises(ExperienceError):
        save_experience(SaveInput("broken", broken), data_root=data_root)
    (data_root / "experiences").mkdir()
    (data_root / "experiences" / "corrupt.json").write_text("{", encoding="utf-8")
    assert list_experiences(data_root) == ()


def test_activation_installs_from_the_catalog_and_replaces_the_whole_set(
    tmp_path: Path,
) -> None:
    data_root = _data_root(tmp_path)
    catalog_root = _catalog(tmp_path)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    sync_experiences(catalog_root, data_root=data_root)
    # Something else is active before: the Experience deactivates it.
    install(archive(Source(OTHER, "other", "1.0.0"), scratch)[0], data_root=data_root)
    activate_plugin(
        StoreActivateInput(OTHER, None, None),
        data_root=data_root,
        spaces=spaces(data_root),
        environment=FakeWheels(),
    )

    wheels = FakeWheels()
    host = spaces(data_root)
    activation = activate_experience(
        ActivateInput(ExperienceId("before_the_war")),
        data_root=data_root,
        catalog_root=catalog_root,
        spaces=host,
        environment=wheels,
    )

    assert [item.installation.manifest.plugin_id for item in activation.installed] == [
        CONVERTER,
        THEME,
    ]
    assert [(p.plugin_id, p.order) for p in activation.applied.written] == [
        (CONVERTER, 0),
        (THEME, 1),
    ]
    assert activation.applied.removed == (OTHER,)
    assert pointer(data_root, OTHER) is None
    converter = pointer(data_root, CONVERTER)
    assert isinstance(converter, dict) and converter["order"] == 0
    assert wheels.calls == [("convert-lib>=1",)]
    config = json.loads(
        (data_root / "plugins" / "config" / f"{CONVERTER}.json").read_text(encoding="utf-8")
    )
    assert config == {"strict": True}

    # Activating again caches nothing new.
    again = activate_experience(
        ActivateInput(ExperienceId("before_the_war")),
        data_root=data_root,
        catalog_root=catalog_root,
        spaces=host,
        environment=FakeWheels(),
    )
    assert again.installed == ()


def test_unknown_or_unresolvable_experiences_leave_the_set_untouched(tmp_path: Path) -> None:
    data_root = _data_root(tmp_path)
    catalog_root = _catalog(tmp_path)
    sync_experiences(catalog_root, data_root=data_root)
    for experience_id, message in (
        ("nowhere", "Cannot load Experience"),
        ("unavailable", "Cannot install Experience dependency"),
    ):
        with pytest.raises(ExperienceError, match=message):
            activate_experience(
                ActivateInput(ExperienceId(experience_id)),
                data_root=data_root,
                catalog_root=catalog_root,
                spaces=spaces(data_root),
                environment=FakeWheels(),
            )
    assert not (data_root / "plugins" / "started").exists()


class _Reporter:
    def __init__(self) -> None:
        self.failures: list[Failure] = []

    def deferred(self, failure: Failure, *, cause: Exception) -> None:
        del cause
        self.failures.append(failure)


def _now() -> datetime:
    return datetime(2026, 12, 10, tzinfo=UTC)


def test_first_start_bootstrap_activates_the_default_experience_once(tmp_path: Path) -> None:
    data_root = _data_root(tmp_path)
    installer = CatalogInstaller(
        data_root=data_root,
        catalog_root=_catalog(tmp_path),
        spaces=spaces(data_root),
        environment=FakeWheels(),
    )
    reporter = _Reporter()

    first = bootstrap(FileStore(data_root), installer=installer, reporter=reporter, now=_now)
    assert isinstance(first, Applied) and reporter.failures == []
    assert pointer(data_root, CONVERTER) is not None and pointer(data_root, THEME) is not None
    assert (data_root / "plugins" / "bootstrap.json").is_file()

    # The marker is published: the next start leaves the owner's choices alone.
    activate_plugin(
        StoreActivateInput(THEME, None, None),
        data_root=data_root,
        spaces=spaces(data_root),
        environment=FakeWheels(),
    )
    second = bootstrap(FileStore(data_root), installer=installer, reporter=reporter, now=_now)
    assert second.kind == "already_recorded"


def test_bootstrap_defers_when_the_default_experience_cannot_activate(tmp_path: Path) -> None:
    data_root = _data_root(tmp_path)
    catalog_root = catalog(
        tmp_path / "catalog", [], [experience("before_the_war", [(OTHER, None, {})])]
    )
    reporter = _Reporter()
    outcome = bootstrap(
        FileStore(data_root),
        installer=CatalogInstaller(
            data_root=data_root,
            catalog_root=catalog_root,
            spaces=spaces(data_root),
            environment=FakeWheels(),
        ),
        reporter=reporter,
        now=_now,
    )
    assert isinstance(outcome, Deferred)
    assert [failure.stage for failure in reporter.failures] == ["activation"]
    # The curated documents were synced; no marker, so the next start tries again.
    assert (data_root / "experiences" / "before_the_war.json").is_file()
    assert not (data_root / "plugins" / "bootstrap.json").exists()
