from pathlib import PurePosixPath
from typing import Self

from backend_logic.plugins.package.contracts import (
    AddFiles,
    AddInjection,
    InjectionFiles,
    OverrideFiles,
    OverrideInjection,
    PackageError,
    PackageTree,
    WrapFile,
    WrapInjection,
)

from .container import Container
from .contracts import Input

_APPLICATIONS = ("backend_logic", "backend_frontend")


def _directory(target: str) -> PurePosixPath:
    return PurePosixPath(*target.split("."))


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("tree validation requires input")
        return self.container.input

    def normalize_entries(self) -> Self:
        """Reject absolute/traversal names, links and special files; drop `__pycache__`.

        Bytecode caches are never package content: Python may write them next to plugin
        modules at runtime, so they are skipped here and never packed. Directories are the
        explicit directory entries plus every parent of a file (archives may omit them).
        """
        files: set[PurePosixPath] = set()
        directories: set[PurePosixPath] = set()
        for entry in self._input().entries:
            name = entry.name
            if not name or "\\" in name or "\0" in name or name.startswith("/"):
                raise PackageError(f"unsafe path {name!r}")
            parts = name.rstrip("/").split("/")
            if any(part in ("", ".", "..") for part in parts):
                raise PackageError(f"unsafe path {name!r}")
            path = PurePosixPath(*parts)
            if entry.kind == "symlink":
                raise PackageError(f"symbolic links are not allowed: {path}")
            if entry.kind == "other":
                raise PackageError(f"special files are not allowed: {path}")
            if "__pycache__" in path.parts:
                continue
            if path in files or path in directories:
                raise PackageError(f"duplicate entry {path}")
            if entry.kind == "file":
                files.add(path)
            else:
                directories.add(path)
        for path in files:
            directories.update(parent for parent in path.parents if parent != PurePosixPath("."))
        clashes = sorted(files & directories)
        if clashes:
            raise PackageError(f"entry is both a file and a directory: {clashes[0]}")
        self.container.files = tuple(sorted(files))
        self.container.directories = frozenset(directories)
        return self

    def classify_files(self) -> Self:
        """Every file is plugin.json, frontend/tests content, or belongs to one injection.

        Add directories own their whole subtree. Override directories hold only module files
        (no `__init__.py`, no generated `run__*` names); a wrap directory holds only `wrap.py`;
        a directory with both modes takes `wrap.py` as the wrapper. Other application
        directories may only lead to declared injection directories.
        """
        files = self.container.files
        directories = self.container.directories
        if files is None or directories is None:
            raise RuntimeError("classification requires normalized entries")
        injections = self._input().manifest.injections

        add_dirs: dict[PurePosixPath, AddInjection] = {}
        override_dirs: dict[PurePosixPath, OverrideInjection] = {}
        wrap_dirs: dict[PurePosixPath, WrapInjection] = {}
        for injection in injections:
            directory = _directory(injection.target)
            if isinstance(injection, AddInjection):
                add_dirs[directory] = injection
            elif isinstance(injection, OverrideInjection):
                override_dirs[directory] = injection
            else:
                wrap_dirs[directory] = injection
        declared = set(add_dirs) | set(override_dirs) | set(wrap_dirs)
        leading = {parent for directory in declared for parent in directory.parents} | declared

        def owning_add(path: PurePosixPath) -> PurePosixPath | None:
            for directory in add_dirs:
                if path == directory or directory in path.parents:
                    return directory
            return None

        for directory in sorted(directories):
            top = directory.parts[0]
            if top in ("frontend", "tests"):
                continue
            if top not in _APPLICATIONS:
                raise PackageError(
                    f"{directory}: only plugin.json, application injection directories, "
                    "frontend/ and tests/ are allowed at the package root"
                )
            if owning_add(directory) is None and directory not in leading:
                raise PackageError(
                    f"{directory}: directory is not a declared injection directory "
                    "or one of its parents (override and wrap directories are flat)"
                )

        add_files: dict[PurePosixPath, list[PurePosixPath]] = {d: [] for d in add_dirs}
        override_modules: dict[PurePosixPath, list[str]] = {d: [] for d in override_dirs}
        wrap_files: dict[PurePosixPath, PurePosixPath] = {}
        for path in files:
            top = path.parts[0]
            if path == PurePosixPath("plugin.json"):
                continue
            if top in ("frontend", "tests") and len(path.parts) > 1:
                continue
            if top not in _APPLICATIONS:
                raise PackageError(
                    f"{path}: files outside plugin.json, injection directories, frontend/ "
                    "and tests/ are not allowed"
                )
            add_directory = owning_add(path)
            if add_directory is not None:
                if path.suffix == ".py":
                    add_files[add_directory].append(path)
                continue
            parent = path.parent
            if parent in wrap_dirs and path.name == "wrap.py":
                wrap_files[parent] = path
                continue
            if parent in override_dirs:
                if path.suffix != ".py" or path.name == "__init__.py":
                    raise PackageError(
                        f"{path}: override directories contain only module files, "
                        "never __init__.py or other files"
                    )
                if path.name.startswith("run__"):
                    raise PackageError(f"{path}: run__* module names are reserved")
                override_modules[parent].append(path.stem)
                continue
            if parent in wrap_dirs:
                raise PackageError(f"{path}: a wrap directory contains only wrap.py")
            raise PackageError(f"{path}: file is outside the declared injection directories")

        classified: list[InjectionFiles] = []
        for injection in injections:
            directory = _directory(injection.target)
            if isinstance(injection, AddInjection):
                classified.append(AddFiles(injection, directory, tuple(add_files[directory])))
            elif isinstance(injection, OverrideInjection):
                classified.append(
                    OverrideFiles(injection, directory, tuple(sorted(override_modules[directory])))
                )
            else:
                wrap_file = wrap_files.get(directory)
                if wrap_file is None:
                    raise PackageError(f"{directory}: wrap injection without wrap.py")
                classified.append(WrapFile(injection, wrap_file))
        self.container.injections = tuple(classified)
        return self

    def check_required_files(self) -> Self:
        files = self.container.files
        injections = self.container.injections
        if files is None or injections is None:
            raise RuntimeError("required-file checks need classified files")
        present = set(files)
        if PurePosixPath("plugin.json") not in present:
            raise PackageError("plugin.json is missing at the package root")
        for item in injections:
            if isinstance(item, AddFiles) and item.directory / "__init__.py" not in present:
                raise PackageError(f"{item.directory}: an added package needs __init__.py")
            if isinstance(item, OverrideFiles) and not item.modules:
                raise PackageError(f"{item.directory}: override injection without modules")
        frontend = self._input().manifest.frontend
        if frontend is not None and frontend.entry not in present:
            raise PackageError(f"frontend entry {frontend.entry} is missing")
        return self

    def materialize(self) -> PackageTree:
        files = self.container.files
        injections = self.container.injections
        if files is None or injections is None:
            raise RuntimeError("tree validation is incomplete")
        return PackageTree(files=files, injections=injections)
