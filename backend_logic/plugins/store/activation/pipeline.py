"""Apply one activation change: environment first, then pointers and configs, all or none."""

from pathlib import Path
from typing import Self

from backend_logic.plugins.boot.pointers.contracts import STARTED_DIRECTORY, ActivePointer
from backend_logic.plugins.boot.pointers.run import run as read_pointers
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.environment.contracts import Input as EnvironmentInput
from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.environment.rebuild.run import run as rebuild_environment
from backend_logic.plugins.journal.sink import JournalSink
from backend_logic.plugins.space.handle import PluginSpace
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.store.contracts import Applied, Change
from backend_logic.plugins.store.selection import requirements
from backend_logic.storage.files import FileStore, JsonValue

from .container import Container


def _pointer_path(plugin_id: PluginId) -> str:
    return f"{STARTED_DIRECTORY}/{plugin_id}.json"


def _rank(pointer: ActivePointer) -> tuple[int, str]:
    return (pointer.order, pointer.plugin_id)


def _ordered(pointers: list[ActivePointer]) -> tuple[ActivePointer, ...]:
    """Boot order of pointers: (order, plugin id), as `boot.pointers` reads them."""
    return tuple(sorted(pointers, key=_rank))


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Change) -> Self:
        touched = [pointer.plugin_id for pointer in initial.write] + list(initial.remove)
        if len(set(touched)) != len(touched):
            raise ValueError("an activation change touches each plugin id once")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Change:
        if self.container.input is None:
            raise RuntimeError("activation requires a change")
        return self.container.input

    def snapshot(self, *, data_root: Path, spaces: SpaceHost) -> Self:
        """Read everything the change replaces before anything is written."""
        change = self._input()
        store = FileStore(data_root)
        files: dict[PluginId, bytes | None] = {}
        for plugin_id in [pointer.plugin_id for pointer in change.write] + list(change.remove):
            try:
                files[plugin_id] = store.read_bytes(_pointer_path(plugin_id))
            except FileNotFoundError:
                files[plugin_id] = None
        self.container.files_before = files
        self.container.configs_before = {
            plugin_id: PluginSpace(spaces, plugin_id).read_config() for plugin_id in change.configs
        }
        self.container.previous = read_pointers(data_root).pointers
        return self

    def plan_set(self) -> Self:
        previous = self.container.previous
        files = self.container.files_before
        if previous is None or files is None:
            raise RuntimeError("planning requires the snapshot")
        change = self._input()
        touched = set(files)
        current = [pointer for pointer in previous if pointer.plugin_id not in touched]
        current.extend(change.write)
        self.container.current = _ordered(current)
        self.container.removed = tuple(
            plugin_id for plugin_id in change.remove if files[plugin_id] is not None
        )
        return self

    def build_environment(self, *, data_root: Path, environment: WheelInstaller) -> Self:
        """The resulting set's wheels are installed before any pointer moves, so a failed
        install leaves the activation set exactly as it was."""
        current = self.container.current
        if current is None:
            raise RuntimeError("the environment follows the planned set")
        wanted = requirements(self._input().installations, current)
        self.container.environment = rebuild_environment(
            EnvironmentInput(requirements=wanted), data_root=data_root, installer=environment
        )
        return self

    def write_pointers(self, *, data_root: Path) -> Self:
        if self.container.environment is None or self.container.removed is None:
            raise RuntimeError("pointers move after the environment is ready")
        store = FileStore(data_root)
        for pointer in self._input().write:
            document: dict[str, JsonValue] = {
                "plugin_id": pointer.plugin_id,
                "version": str(pointer.version),
                "sha256": pointer.sha256,
                "order": pointer.order,
            }
            store.write_json(_pointer_path(pointer.plugin_id), document)
        for plugin_id in self.container.removed:
            store.path(_pointer_path(plugin_id)).unlink(missing_ok=True)
        self.container.pointers_written = True
        return self

    def write_configs(self, *, spaces: SpaceHost) -> Self:
        if not self.container.pointers_written:
            raise RuntimeError("configs follow the pointers")
        for plugin_id, config in self._input().configs.items():
            PluginSpace(spaces, plugin_id).write_config(config)
        self.container.configs_written = True
        return self

    def roll_back(self, *, data_root: Path, spaces: SpaceHost, environment: WheelInstaller) -> Self:
        """Restore the touched pointer files and configs, then the previous environment.

        Runs after a failure the caller re-raises. A failure while restoring propagates in
        its place, with the original failure chained as its context.
        """
        files = self.container.files_before
        configs = self.container.configs_before
        previous = self.container.previous
        if files is None or configs is None or previous is None:
            raise RuntimeError("rollback requires the snapshot")
        store = FileStore(data_root)
        for plugin_id, payload in files.items():
            if payload is None:
                store.path(_pointer_path(plugin_id)).unlink(missing_ok=True)
            else:
                store.write_bytes(_pointer_path(plugin_id), payload)
        for plugin_id, config in configs.items():
            PluginSpace(spaces, plugin_id).write_config(config)
        if self.container.environment is not None and self.container.environment.changed:
            rebuild_environment(
                EnvironmentInput(requirements=requirements(self._input().installations, previous)),
                data_root=data_root,
                installer=environment,
            )
        return self

    def journal(self, *, data_root: Path) -> Self:
        if not self.container.configs_written or self.container.removed is None:
            raise RuntimeError("journaling follows the applied change")
        journal = JournalSink(data_root)
        for pointer in self._input().write:
            journal.event(
                pointer.plugin_id,
                "activated",
                {"version": str(pointer.version), "sha256": pointer.sha256, "order": pointer.order},
            )
        for plugin_id in self.container.removed:
            journal.event(plugin_id, "deactivated", {})
        self.container.journaled = True
        return self

    def materialize(self) -> Applied:
        c = self.container
        if (
            not c.journaled
            or c.previous is None
            or c.current is None
            or c.removed is None
            or c.environment is None
        ):
            raise RuntimeError("activation is incomplete")
        return Applied(
            previous=c.previous,
            current=c.current,
            written=self._input().write,
            removed=c.removed,
            environment=c.environment,
        )
