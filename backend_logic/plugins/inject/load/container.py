from dataclasses import dataclass

from backend_logic.plugins.inject.finder.contracts import InstalledInjection

from .contracts import ImportBlamed


@dataclass
class Container:
    input: InstalledInjection | None = None
    modules: tuple[str, ...] | None = None
    imported: tuple[str, ...] | None = None
    failed_module: str | None = None
    error: Exception | None = None
    blame: ImportBlamed | None = None
