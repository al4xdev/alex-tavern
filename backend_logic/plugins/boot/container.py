from dataclasses import dataclass, field

from backend_logic.plugins.boot.blame.contracts import BlameEntry
from backend_logic.plugins.boot.pointers.contracts import Output as Pointers
from backend_logic.plugins.contracts import Exclusion, PluginId
from backend_logic.plugins.inject.contracts import InjectionPlan
from backend_logic.plugins.inject.finder.contracts import InstalledInjection
from backend_logic.plugins.inject.load.contracts import Output as ImportOutcome
from backend_logic.plugins.journal.sink import JournalSink

from .contracts import Input, LoadedPlugin


@dataclass
class Container:
    input: Input | None = None
    journal: JournalSink | None = None
    pointers: Pointers | None = None
    blamed: dict[PluginId, BlameEntry] | None = None
    # Admitted plugins by id, in pointer order; exclusions accumulate across every step.
    admitted: dict[PluginId, LoadedPlugin] = field(default_factory=dict)
    disabled: dict[PluginId, Exclusion] = field(default_factory=dict)
    ordered: tuple[PluginId, ...] | None = None
    plan: InjectionPlan | None = None
    space_configured: bool = False
    import_path_extended: bool = False
    installed: InstalledInjection | None = None
    imported: ImportOutcome | None = None
    settings_materialized: bool = False
    journaled: bool = False
