import ast
import os
from pathlib import Path, PurePosixPath
from typing import Self

from backend_logic.plugins.package.contracts import (
    AddFiles,
    AdmittedPackage,
    OverrideFiles,
    PackageEntry,
    PackageError,
)
from backend_logic.plugins.package.manifest.run import run as decode_manifest
from backend_logic.plugins.package.tree.contracts import Input as TreeInput
from backend_logic.plugins.package.tree.run import run as validate_tree
from backend_logic.storage.files import FileStore, JsonValue

from .container import Container


def _name(entry: os.DirEntry[str]) -> str:
    return entry.name


def _walk(root: Path, relative: PurePosixPath, entries: list[PackageEntry]) -> None:
    with os.scandir(root / relative) as iterator:
        children = sorted(iterator, key=_name)
    for child in children:
        name = relative / child.name
        if child.is_symlink():
            entries.append(PackageEntry(str(name), "symlink"))
        elif child.is_dir(follow_symlinks=False):
            entries.append(PackageEntry(str(name), "directory"))
            if child.name != "__pycache__":
                _walk(root, name, entries)
        elif child.is_file(follow_symlinks=False):
            entries.append(PackageEntry(str(name), "file"))
        else:
            entries.append(PackageEntry(str(name), "other"))


def _defines_run(tree: ast.Module) -> bool:
    return any(
        isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "run"
        for node in tree.body
    )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Path) -> Self:
        if not initial.is_absolute():
            raise PackageError("package root must be an absolute path")
        if not initial.is_dir() or initial.is_symlink():
            raise PackageError("package root must be a real directory")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _root(self) -> Path:
        if self.container.input is None:
            raise RuntimeError("admission requires a package root")
        return self.container.input

    def read_manifest(self) -> Self:
        """plugin.json is strict JSON (duplicate keys rejected) read without following links."""
        try:
            document: JsonValue = FileStore(self._root()).read_json("plugin.json")
        except FileNotFoundError:
            raise PackageError("plugin.json is missing at the package root") from None
        except (OSError, ValueError, UnicodeDecodeError) as error:
            raise PackageError(f"plugin.json is not readable strict JSON: {error}") from None
        self.container.manifest = decode_manifest(document)
        return self

    def list_entries(self) -> Self:
        entries: list[PackageEntry] = []
        _walk(self._root(), PurePosixPath(), entries)
        self.container.entries = tuple(entries)
        return self

    def validate_tree(self) -> Self:
        manifest = self.container.manifest
        entries = self.container.entries
        if manifest is None or entries is None:
            raise RuntimeError("tree validation requires the manifest and entries")
        self.container.tree = validate_tree(TreeInput(manifest=manifest, entries=entries))
        return self

    def compile_modules(self) -> Self:
        """Syntax-compile every injected Python file; an overriding run.py must define run.

        Wrapping relies on `P/run.py` defining `run`; a plugin that replaces that file must
        keep the contract so wrappers composed over it stay valid.
        """
        tree = self.container.tree
        if tree is None:
            raise RuntimeError("compilation requires a validated tree")
        root = self._root()
        sources: list[PurePosixPath] = []
        run_overrides: set[PurePosixPath] = set()
        for item in tree.injections:
            if isinstance(item, AddFiles):
                sources.extend(item.python_files)
            elif isinstance(item, OverrideFiles):
                for module in item.modules:
                    sources.append(item.directory / f"{module}.py")
                    if module == "run":
                        run_overrides.add(item.directory / "run.py")
            else:
                sources.append(item.wrap_file)
        for relative in sources:
            path = root / relative
            try:
                source = path.read_bytes().decode("utf-8")
                syntax = ast.parse(source, filename=str(path))
                compile(syntax, str(path), "exec", dont_inherit=True)
            except SyntaxError as error:
                raise PackageError(
                    f"{relative}: syntax error at line {error.lineno}: {error.msg}"
                ) from None
            except (OSError, ValueError) as error:
                raise PackageError(f"{relative}: unreadable Python source: {error}") from None
            if relative in run_overrides and not _defines_run(syntax):
                raise PackageError(f"{relative}: an overriding run.py must define run")
        self.container.compiled = True
        return self

    def materialize(self) -> AdmittedPackage:
        manifest = self.container.manifest
        tree = self.container.tree
        if manifest is None or tree is None or not self.container.compiled:
            raise RuntimeError("admission is incomplete")
        return AdmittedPackage(root=self._root(), manifest=manifest, tree=tree)
