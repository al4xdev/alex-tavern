"""Sync the curated Experiences and install reviewed curated plugin releases.

The rebuild has no remote hub: the curated catalog is the repository's bundled
`plugins/` tree. `sync` materializes its Experiences under the data root (the original
hub sync) and `install` packs and caches one curated release by its deterministic
digest, both through the same plugin store runs the application uses. Installing does
not activate anything; activation takes effect at the next boot like every other change.
"""

from __future__ import annotations

# ruff: noqa: E402
import sys
from pathlib import Path

# Run as `python tools/<name>.py`: the repository root is added for the application packages.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
import json
import os

from backend_logic.plugins.contracts import parse_plugin_id
from backend_logic.plugins.experiences.sync.run import run as sync_experiences
from backend_logic.plugins.package.version import SemVer
from backend_logic.plugins.store.curated.contracts import Input as CuratedInput
from backend_logic.plugins.store.curated.run import run as install_curated
from backend_logic.storage.files import JsonValue

REPOSITORY = Path(__file__).resolve().parents[1]


def _default_data_root() -> Path:
    # The application's own resolution: ROLEPLAY_DATA_DIR, else `.data` in the CWD.
    return Path(os.path.abspath(os.environ.get("ROLEPLAY_DATA_DIR") or ".data"))


def sync(*, data_root: Path, catalog_root: Path) -> dict[str, JsonValue]:
    synced = sync_experiences(catalog_root, data_root=data_root)
    return {"experiences": [str(experience_id) for experience_id in synced]}


def install(
    plugin_id: str, version: str | None, *, data_root: Path, catalog_root: Path
) -> dict[str, JsonValue]:
    parsed = parse_plugin_id(plugin_id)
    if parsed is None:
        raise ValueError(f"Invalid plugin id: {plugin_id!r}")
    installed = install_curated(
        CuratedInput(parsed, None if version is None else SemVer.parse(version), None),
        data_root=data_root,
        catalog_root=catalog_root,
    )
    manifest = installed.installation.manifest
    return {
        "plugin_id": str(manifest.plugin_id),
        "version": str(manifest.version),
        "sha256": str(installed.installation.sha256),
        "path": str(installed.installation.package.root),
        "created": installed.created,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=None)
    parser.add_argument("--catalog-root", type=Path, default=REPOSITORY / "plugins")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sync")
    install_parser = commands.add_parser("install")
    install_parser.add_argument("plugin_id")
    install_parser.add_argument("--version")
    args = parser.parse_args(argv)
    data_root: Path = (args.data_root or _default_data_root()).resolve()
    catalog_root: Path = args.catalog_root.resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    try:
        result = (
            sync(data_root=data_root, catalog_root=catalog_root)
            if args.command == "sync"
            else install(
                args.plugin_id, args.version, data_root=data_root, catalog_root=catalog_root
            )
        )
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
