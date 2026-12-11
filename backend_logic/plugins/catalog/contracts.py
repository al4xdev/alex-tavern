"""The curated catalog shipped with the application (plugins2.md section 6).

The catalog root (the repository's `plugins/`) holds one source directory per official plugin
(`<root>/<directory>/plugin.json`) and the curated Experiences (`<root>/experiences/*.json`,
images under `<root>/experiences/assets/`). There is no remote hub: the hub repository still
publishes the retired plugin API. A release is keyed like an installed archive: the SHA-256 of
the deterministic pack of its source directory.
"""

from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.experiences.contracts import Experience
from backend_logic.plugins.package.contracts import PluginManifest, Sha256Digest

EXPERIENCES_SOURCE = "experiences"


@dataclass(frozen=True)
class Release:
    """One admitted plugin source directory; `artifact` is its catalog-relative name."""

    manifest: PluginManifest
    sha256: Sha256Digest
    source: Path
    artifact: str


@dataclass(frozen=True)
class BundledExperience:
    """A curated Experience; `experience.image` is the bundled relative path (or empty) and
    `image` the absolute asset file it names."""

    experience: Experience
    manifest: str
    image: Path | None


@dataclass(frozen=True)
class Catalog:
    releases: tuple[Release, ...]
    experiences: tuple[BundledExperience, ...]
