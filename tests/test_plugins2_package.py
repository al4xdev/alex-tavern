"""Package admission (plugin.json, tree, syntax) and the deterministic package digest."""

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path, PurePosixPath

import pytest
from test_plugins2_fakes import FixturePlugin, alpha, beta, gamma, write_files

from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import (
    AddFiles,
    OverrideFiles,
    PackageEntry,
    PackageError,
    WrapFile,
)
from backend_logic.plugins.package.manifest.run import run as decode_manifest
from backend_logic.plugins.package.pack.run import run as pack
from backend_logic.plugins.package.tree.contracts import Input as TreeInput
from backend_logic.plugins.package.tree.run import run as validate_tree
from backend_logic.plugins.package.version import SemVer, VersionConstraint
from backend_logic.storage.files import JsonValue


def _rejected(root: Path) -> str:
    with pytest.raises(PackageError) as caught:
        admit(root)
    return str(caught.value)


def _with_manifest(root: Path, change: Callable[[dict[str, JsonValue]], None]) -> Path:
    path = root / "plugin.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    change(document)
    path.write_text(json.dumps(document), encoding="utf-8")
    return root


def test_admission_classifies_each_injection_role(tmp_path: Path) -> None:
    package = admit(beta().write(tmp_path / "beta"))
    manifest = package.manifest
    assert manifest.plugin_id == "fixture.beta"
    assert str(manifest.version) == "0.3.1"
    assert manifest.requires[0].constraint.text == "^1.0.0"
    roles = package.tree.injections
    assert isinstance(roles[0], OverrideFiles)
    assert roles[0].modules == ("words",)
    assert isinstance(roles[1], WrapFile)
    assert roles[1].wrap_file == PurePosixPath("backend_logic/demo/greet/wrap.py")
    assert roles[1].injection.on_error == "abort"
    added = admit(alpha().write(tmp_path / "alpha")).tree.injections[0]
    assert isinstance(added, AddFiles)
    assert added.python_files == (PurePosixPath("backend_logic/extensions/alpha/__init__.py"),)
    fallback = admit(gamma().write(tmp_path / "gamma")).tree.injections[0]
    assert isinstance(fallback, WrapFile) and fallback.injection.on_error == "fallback"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda document: document.update(extra=1), "unknown keys ['extra']"),
        (lambda document: document.pop("license"), "missing keys ['license']"),
        (lambda document: document.update(schema_version=1), "must be the integer 2"),
        (lambda document: document.update(id="Fixture.Alpha"), "invalid plugin id"),
        (lambda document: document.update(id="fixture..alpha"), "invalid plugin id"),
        (lambda document: document.update(namespace="Alpha"), "invalid namespace"),
        (lambda document: document.update(namespace="1alpha"), "invalid namespace"),
        (lambda document: document.update(version="1.0"), "not a strict SemVer"),
        (lambda document: document.update(version="01.0.0"), "not a strict SemVer"),
        (lambda document: document.update(authors=[]), "at least one author"),
        (lambda document: document.update(permissions=["filesystem"]), "unknown permission"),
        (
            lambda document: document.update(requires=[{"id": "fixture.other", "version": "^x"}]),
            "requires[0].version",
        ),
        (
            lambda document: document.update(
                injections=[{"target": "backend_logic.plugins.boot", "mode": "wrap"}]
            ),
            "boot closure",
        ),
        (
            lambda document: document.update(
                injections=[{"target": "backend_frontend.http.supervisor", "mode": "wrap"}]
            ),
            "boot closure",
        ),
        (
            lambda document: document.update(injections=[{"target": "src.runner", "mode": "wrap"}]),
            "not a dotted package below an application",
        ),
        (
            lambda document: document.update(
                injections=[
                    {"target": "backend_logic.demo.greet", "mode": "add", "on_error": "abort"}
                ]
            ),
            "only allowed for mode 'wrap'",
        ),
    ],
)
def test_manifest_rejections(
    tmp_path: Path, change: Callable[[dict[str, JsonValue]], None], expected: str
) -> None:
    root = _with_manifest(alpha().write(tmp_path / "plugin"), change)
    assert expected in _rejected(root)


def test_tree_rejects_symlinks(tmp_path: Path) -> None:
    root = alpha().write(tmp_path / "plugin")
    os.symlink(root / "plugin.json", root / "backend_logic/extensions/alpha/link.py")
    assert "symbolic links are not allowed" in _rejected(root)


def test_tree_rejects_traversal_and_absolute_names() -> None:
    manifest = decode_manifest(alpha().manifest())
    for name in ("../plugin.json", "backend_logic/../x.py", "/etc/passwd", "a\\b.py"):
        entries = (PackageEntry("plugin.json", "file"), PackageEntry(name, "file"))
        with pytest.raises(PackageError, match="unsafe path"):
            validate_tree(TreeInput(manifest=manifest, entries=entries))


def test_tree_rejects_files_outside_declared_directories(tmp_path: Path) -> None:
    stray = alpha().write(tmp_path / "stray")
    write_files(stray, {"backend_logic/demo/other.py": "x = 1\n"})
    assert "outside the declared injection directories" in _rejected(stray)

    root_file = alpha().write(tmp_path / "root-file")
    write_files(root_file, {"setup.py": ""})
    assert "files outside plugin.json" in _rejected(root_file)

    undeclared = alpha().write(tmp_path / "undeclared")
    write_files(undeclared, {"backend_logic/roles/director/x.py": ""})
    assert "not a declared injection directory" in _rejected(undeclared)

    # frontend/ and tests/ are free-form; __pycache__ is never package content.
    free = alpha().write(tmp_path / "free")
    write_files(free, {"frontend/main.js": "", "tests/test_x.py": "", "__pycache__/x.pyc": ""})
    admit(free)


def test_override_directories_hold_only_flat_module_files(tmp_path: Path) -> None:
    with_init = beta().write(tmp_path / "init")
    write_files(with_init, {"backend_logic/demo/greet/__init__.py": ""})
    assert "never __init__.py" in _rejected(with_init)

    with_subdirectory = beta().write(tmp_path / "subdir")
    write_files(with_subdirectory, {"backend_logic/demo/greet/nested/words.py": ""})
    assert "override and wrap directories are flat" in _rejected(with_subdirectory)

    with_data = beta().write(tmp_path / "data")
    write_files(with_data, {"backend_logic/demo/greet/words.txt": ""})
    assert "contain only module files" in _rejected(with_data)


def test_wrap_requires_wrap_py_and_nothing_else(tmp_path: Path) -> None:
    missing = gamma().write(tmp_path / "missing")
    (missing / "backend_logic/demo/fetch/wrap.py").unlink()
    assert "wrap injection without wrap.py" in _rejected(missing)

    extra = gamma().write(tmp_path / "extra")
    write_files(extra, {"backend_logic/demo/fetch/helper.py": ""})
    assert "a wrap directory contains only wrap.py" in _rejected(extra)


def test_add_requires_init_and_python_must_compile(tmp_path: Path) -> None:
    no_init = alpha().write(tmp_path / "no-init")
    (no_init / "backend_logic/extensions/alpha/__init__.py").rename(
        no_init / "backend_logic/extensions/alpha/core.py"
    )
    assert "needs __init__.py" in _rejected(no_init)

    broken = alpha().write(tmp_path / "broken")
    write_files(broken, {"backend_logic/demo/greet/wrap.py": "def wrap(:\n"})
    assert "syntax error at line 1" in _rejected(broken)


def test_same_tree_same_digest_and_any_byte_changes_it(tmp_path: Path) -> None:
    first = beta().write(tmp_path / "first")
    second = tmp_path / "second"
    shutil.copytree(first, second)
    os.utime(second / "plugin.json", (1_000_000, 1_000_000))
    (second / "backend_logic/demo/greet/words.py").chmod(0o600)
    write_files(second, {"backend_logic/demo/greet/__pycache__/words.cpython-314.pyc": "x"})

    packed = pack(admit(first))
    assert pack(admit(first)).archive == packed.archive
    assert pack(admit(second)).sha256 == packed.sha256

    write_files(second, {"backend_logic/demo/greet/words.py": "SALUTATION = 'Howdy!'\n"})
    assert pack(admit(second)).sha256 != packed.sha256


def test_versions_and_constraints() -> None:
    def accepts(constraint: str, version: str) -> bool:
        return VersionConstraint.parse(constraint).satisfied_by(SemVer.parse(version))

    assert accepts("*", "0.0.1-alpha")
    assert accepts("^1.2.0", "1.9.9") and not accepts("^1.2.0", "2.0.0")
    assert accepts("~1.2.0", "1.2.7") and not accepts("~1.2.0", "1.3.0")
    assert accepts(">=1.0.0, <2.0.0", "1.5.0") and not accepts(">=1.0.0, <2.0.0", "2.0.0")
    assert accepts("1.0.0", "1.0.0+build.7") and not accepts("=1.0.0", "1.0.1")
    assert SemVer.parse("1.0.0-alpha").compare(SemVer.parse("1.0.0")) == -1
    assert SemVer.parse("1.0.0-alpha.2").compare(SemVer.parse("1.0.0-alpha.10")) == -1


def test_plugin_fixture_round_trips_through_admission(tmp_path: Path) -> None:
    plugin = FixturePlugin(
        plugin_id="fixture.settings",
        namespace="settings",
        version="1.0.0",
        injections=[],
        files={"frontend/main.js": "export function activate(sdk) {}\n"},
        settings=[{"key": "enabled", "type": "boolean", "label": {"en": "On"}, "default": True}],
    )
    manifest = admit(plugin.write(tmp_path / "settings")).manifest
    assert manifest.injections == ()
    assert manifest.settings[0].key == "enabled" and manifest.settings[0].default is True
