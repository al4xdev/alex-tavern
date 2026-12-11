"""Builders shared by the plugin lifecycle and route tests. No tests live here.

Plugin sources are real Plugins 2 packages on disk; archives are the platform's own
deterministic pack, so an uploaded archive and a bundled release of the same tree have the
same digest. The wheel installer is a fake: no test reaches a package index.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from backend_logic.plugins.environment.contracts import EnvironmentBuildError
from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import PackedPackage
from backend_logic.plugins.package.pack.run import run as pack
from backend_logic.plugins.space.contracts import SpaceSetup
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.storage.files import JsonValue


@dataclass(frozen=True)
class Source:
    """One fixture plugin source. `namespace` names its add package under extensions."""

    plugin_id: str
    namespace: str
    version: str
    name: str = "Fixture"
    permissions: Sequence[str] = ()
    python: Sequence[str] = ()
    requires: Sequence[Mapping[str, str]] = ()
    settings: Sequence[Mapping[str, JsonValue]] = ()
    frontend: bool = False
    backend: bool = True

    def manifest(self) -> dict[str, JsonValue]:
        injections: list[JsonValue] = (
            [{"target": f"backend_logic.extensions.{self.namespace}", "mode": "add"}]
            if self.backend
            else []
        )
        document: dict[str, JsonValue] = {
            "schema_version": 2,
            "id": self.plugin_id,
            "namespace": self.namespace,
            "name": self.name,
            "description": f"{self.name} for lifecycle tests",
            "license": "MIT",
            "version": self.version,
            "authors": ["Tests"],
            "requires": [dict(item) for item in self.requires],
            "permissions": list(self.permissions),
            "injections": injections,
        }
        if self.settings:
            document["settings"] = [dict(item) for item in self.settings]
        if self.frontend:
            document["frontend"] = {"entry": "frontend/index.js"}
        if self.python:
            document["python"] = {"dependencies": list(self.python)}
        return document

    def write(self, root: Path) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        (root / "plugin.json").write_text(json.dumps(self.manifest(), indent=2), encoding="utf-8")
        if self.backend:
            package = root / "backend_logic" / "extensions" / self.namespace
            package.mkdir(parents=True, exist_ok=True)
            (package / "__init__.py").write_text(f"VERSION = {self.version!r}\n", encoding="utf-8")
        if self.frontend:
            (root / "frontend").mkdir(parents=True, exist_ok=True)
            (root / "frontend" / "index.js").write_text(
                "export function activate(sdk) { return sdk; }\n", encoding="utf-8"
            )
        return root


def packed(source: Source, scratch: Path) -> PackedPackage:
    return pack(admit(source.write(scratch / f"{source.plugin_id}-{source.version}")))


def archive(source: Source, scratch: Path) -> tuple[Path, str]:
    """A ZIP of the source (as an author would upload it) and its digest."""
    package = packed(source, scratch)
    path = scratch / f"{source.plugin_id}-{source.version}.zip"
    path.write_bytes(package.archive)
    return path, package.sha256


def catalog(root: Path, sources: Sequence[Source], experiences: Sequence[JsonValue] = ()) -> Path:
    """A bundled catalog: one directory per source, curated Experiences with one image."""
    root.mkdir(parents=True, exist_ok=True)
    for source in sources:
        source.write(root / f"{source.namespace}-{source.version}")
    if experiences:
        assets = root / "experiences" / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        (assets / "card.svg").write_text("<svg/>", encoding="utf-8")
        for document in experiences:
            assert isinstance(document, dict)
            name = document["id"]
            assert isinstance(name, str)
            (root / "experiences" / f"{name}.json").write_text(
                json.dumps(document), encoding="utf-8"
            )
    return root


def experience(
    experience_id: str, plugins: Sequence[tuple[str, str | None, Mapping[str, JsonValue]]]
) -> dict[str, JsonValue]:
    items: list[JsonValue] = [
        {"id": plugin_id, "version": version, "config": dict(config)}
        for plugin_id, version, config in plugins
    ]
    return {
        "schema_version": 1,
        "id": experience_id,
        "name": experience_id.replace("-", " ").title(),
        "description": "A curated set",
        "image": "assets/card.svg",
        "plugins": items,
    }


@dataclass
class FakeWheels:
    """WheelInstaller fake: records each requested set and writes one file per requirement."""

    fail: bool = False
    calls: list[tuple[str, ...]] = field(default_factory=list)

    def install(self, requirements: tuple[str, ...], target: Path) -> None:
        self.calls.append(requirements)
        if self.fail:
            raise EnvironmentBuildError(f"cannot install {', '.join(requirements)}")
        for index, requirement in enumerate(requirements):
            (target / f"wheel-{index}.txt").write_text(requirement, encoding="utf-8")


@dataclass
class FakeRestart:
    requests: int = 0

    def request_restart(self) -> None:
        self.requests += 1


def spaces(data_root: Path) -> SpaceHost:
    """A host local to one test's data root (never the process-wide boot slot)."""
    return SpaceHost(SpaceSetup(data_root=data_root))


def pointer(data_root: Path, plugin_id: str) -> JsonValue:
    path = data_root / "plugins" / "started" / f"{plugin_id}.json"
    if not path.exists():
        return None
    decoded: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    return decoded
