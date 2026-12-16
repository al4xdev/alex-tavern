import sys
from typing import Self

from backend_logic.plugins.boot.blame.read.run import run as read_blame
from backend_logic.plugins.boot.blame.record.contracts import Input as BlameInput
from backend_logic.plugins.boot.blame.record.run import run as record_blame
from backend_logic.plugins.boot.pointers.run import run as read_pointers
from backend_logic.plugins.contracts import Exclusion
from backend_logic.plugins.inject.finder.run import run as install_finder
from backend_logic.plugins.inject.load.contracts import ImportBlamed, Imported
from backend_logic.plugins.inject.load.run import run as import_targets
from backend_logic.plugins.inject.plan.contracts import Input as PlanInput
from backend_logic.plugins.inject.plan.run import run as plan_injection
from backend_logic.plugins.journal.sink import JournalSink
from backend_logic.plugins.ordering.contracts import Candidate
from backend_logic.plugins.ordering.contracts import Input as OrderingInput
from backend_logic.plugins.ordering.run import run as order_plugins
from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import PackageError
from backend_logic.plugins.space.configure.run import run as configure_space
from backend_logic.plugins.space.contracts import SpaceSetup
from backend_logic.plugins.space.run import run as open_space
from backend_logic.storage.files import FileStore, JsonValue

from .container import Container
from .contracts import BootReport, BootRetry, Input, LoadedPlugin, Outcome


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        if not initial.data_root.is_absolute() or not initial.core_root.is_absolute():
            raise ValueError("boot requires absolute data and core roots")
        if not initial.data_root.is_dir():
            raise NotADirectoryError("boot requires an existing data root")
        pipe = cls()
        pipe.container.input = initial
        pipe.container.journal = JournalSink(initial.data_root)
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("boot requires input")
        return self.container.input

    def _journal(self) -> JournalSink:
        if self.container.journal is None:
            raise RuntimeError("boot requires its journal")
        return self.container.journal

    def read_pointers(self) -> Self:
        pointers = read_pointers(self._input().data_root)
        for invalid in pointers.invalid:
            self.container.disabled[invalid.plugin_id] = Exclusion(
                "invalid_pointer", invalid.message
            )
        self.container.pointers = pointers
        return self

    def read_blame(self) -> Self:
        pointers = self.container.pointers
        if pointers is None:
            raise RuntimeError("blame is keyed by the pointers' fingerprint")
        self.container.blamed = dict(
            read_blame(pointers.fingerprint, data_root=self._input().data_root)
        )
        return self

    def admit_packages(self) -> Self:
        """Each pointer's cached package must admit and declare the pointer's id and version."""
        pointers = self.container.pointers
        if pointers is None:
            raise RuntimeError("admission requires the pointers")
        store = FileStore(self._input().data_root)
        for pointer in pointers.pointers:
            try:
                root = store.path(pointer.cached_path())
                if not root.is_dir():
                    raise PackageError(f"cached package {pointer.cached_path()} is missing")
                package = admit(root)
                manifest = package.manifest
                if manifest.plugin_id != pointer.plugin_id or str(manifest.version) != str(
                    pointer.version
                ):
                    raise PackageError(
                        f"cached package declares {manifest.plugin_id} {manifest.version}, "
                        f"the pointer names {pointer.plugin_id} {pointer.version}"
                    )
            except (PackageError, OSError, ValueError) as error:
                self.container.disabled[pointer.plugin_id] = Exclusion(
                    "invalid_package", str(error)
                )
                continue
            self.container.admitted[pointer.plugin_id] = LoadedPlugin(pointer, package)
        return self

    def exclude_blamed(self) -> Self:
        blamed = self.container.blamed
        if blamed is None:
            raise RuntimeError("exclusion requires the blame record")
        for plugin_id, entry in blamed.items():
            if self.container.admitted.pop(plugin_id, None) is None:
                continue
            where = f" at {entry.location}" if entry.location else ""
            self.container.disabled[plugin_id] = Exclusion(
                "boot_blame",
                f"raised while importing {entry.module}{where} on an earlier boot of this "
                f"activation: {entry.message}",
            )
        return self

    def order_plugins(self) -> Self:
        admitted = self.container.admitted
        output = order_plugins(
            OrderingInput(
                candidates=tuple(
                    Candidate(manifest=plugin.package.manifest, rank=plugin.pointer.order)
                    for plugin in admitted.values()
                ),
                disabled=frozenset(self.container.disabled),
            )
        )
        self.container.disabled.update(output.excluded)
        self.container.ordered = output.ordered
        return self

    def plan_injection(self) -> Self:
        """Planning reads `sys.modules` now: the boot closure is already imported."""
        ordered = self.container.ordered
        if ordered is None:
            raise RuntimeError("planning requires plan order")
        plan = plan_injection(
            PlanInput(
                core_root=self._input().core_root,
                packages=tuple(self.container.admitted[pid].package for pid in ordered),
                loaded_modules=frozenset(sys.modules),
            )
        )
        self.container.disabled.update(plan.excluded)
        self.container.plan = plan
        return self

    def configure_space(self) -> Self:
        """Before any plugin module runs: module-level plugin code may open its space."""
        configure_space(SpaceSetup(data_root=self._input().data_root))
        self.container.space_configured = True
        return self

    def extend_import_path(self) -> Self:
        """Make the plugin environment (`plugins/environment/`, extra wheels) importable.

        Appended, unlike the original's `insert(0)`: a plugin dependency can add modules but
        never shadow the stdlib or a dependency the core already resolves.
        """
        environment = FileStore(self._input().data_root).path("plugins/environment")
        if environment.is_dir() and str(environment) not in sys.path:
            sys.path.append(str(environment))
        self.container.import_path_extended = True
        return self

    def install_finder(self) -> Self:
        plan = self.container.plan
        if (
            plan is None
            or not self.container.space_configured
            or not self.container.import_path_extended
        ):
            raise RuntimeError("installation requires the plan, spaces and import path")
        self.container.installed = install_finder(plan, events=self._journal())
        return self

    def import_targets(self) -> Self:
        installed = self.container.installed
        if installed is None:
            raise RuntimeError("eager import requires the installed finder")
        self.container.imported = import_targets(installed)
        return self

    def import_failed(self) -> bool:
        if self.container.imported is None:
            raise RuntimeError("the eager import has not run")
        return isinstance(self.container.imported, ImportBlamed)

    def record_blame(self) -> Self:
        imported = self.container.imported
        pointers = self.container.pointers
        if not isinstance(imported, ImportBlamed) or pointers is None:
            raise RuntimeError("recording blame requires a blamed import")
        record_blame(
            BlameInput(fingerprint=pointers.fingerprint, blame=imported),
            data_root=self._input().data_root,
        )
        return self

    def materialize_settings(self) -> Self:
        """Declared setting defaults are written once, for keys the config does not have."""
        plan = self.container.plan
        if plan is None or not isinstance(self.container.imported, Imported):
            raise RuntimeError("settings follow a successful eager import")
        for package in plan.plugins:
            settings = package.manifest.settings
            if not settings:
                continue
            space = open_space(package.manifest.plugin_id)
            with space.lock():
                current = space.read_config()
                missing: dict[str, JsonValue] = {
                    setting.key: setting.default
                    for setting in settings
                    if setting.key not in current
                }
                if missing:
                    space.write_config({**current, **missing})
        self.container.settings_materialized = True
        return self

    def journal_boot(self) -> Self:
        """`disabled_for_boot` for every exclusion; `loaded` or `boot_blame` per outcome."""
        journal = self._journal()
        for plugin_id, exclusion in sorted(self.container.disabled.items()):
            journal.event(
                plugin_id,
                "disabled_for_boot",
                {"kind": exclusion.kind, "reason": exclusion.message},
            )
        imported = self.container.imported
        pointers = self.container.pointers
        plan = self.container.plan
        if imported is None or pointers is None or plan is None:
            raise RuntimeError("journaling requires the eager import outcome")
        if isinstance(imported, ImportBlamed):
            for plugin_id in imported.blamed:
                journal.event(
                    plugin_id,
                    "boot_blame",
                    {
                        "module": imported.module,
                        "error_type": imported.error_type,
                        "location": imported.location,
                        "message": imported.message,
                        "fingerprint": pointers.fingerprint,
                    },
                )
        else:
            for package in plan.plugins:
                manifest = package.manifest
                plugin = self.container.admitted[manifest.plugin_id]
                journal.event(
                    manifest.plugin_id,
                    "loaded",
                    {
                        "version": str(manifest.version),
                        "sha256": plugin.pointer.sha256,
                        "permissions": list(manifest.permissions),
                    },
                )
        self.container.journaled = True
        return self

    def materialize(self) -> Outcome:
        c = self.container
        if not c.journaled or c.pointers is None or c.plan is None or c.installed is None:
            raise RuntimeError("boot is incomplete")
        if isinstance(c.imported, ImportBlamed):
            return BootRetry(
                fingerprint=c.pointers.fingerprint,
                blame=c.imported,
                disabled_for_boot=dict(c.disabled),
            )
        if not isinstance(c.imported, Imported) or not c.settings_materialized:
            raise RuntimeError("boot is incomplete")
        return BootReport(
            fingerprint=c.pointers.fingerprint,
            loaded=tuple(c.admitted[package.manifest.plugin_id] for package in c.plan.plugins),
            disabled_for_boot=dict(c.disabled),
            ignored_pointer_files=c.pointers.ignored_files,
            plan=c.plan,
            fallback=c.installed.fallback,
        )
