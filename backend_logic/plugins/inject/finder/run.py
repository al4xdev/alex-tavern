from backend_logic.plugins.inject.contracts import EventSink, InjectionPlan

from .contracts import InstalledInjection
from .pipeline import Pipe


def run(initial: InjectionPlan, *, events: EventSink) -> InstalledInjection:
    """Install the plan into this process's sys.meta_path (process-wide, irreversible).

    Raises InjectionInstallError, before any effect, when the imported core is not the plan's
    core root or a planned module was already imported.
    """
    # fmt: off
    return (
        Pipe.get(initial)
            .collect_planned_names()
                .check_core_root()
                .check_not_imported()
                    .install(events=events)
            .materialize()
    )
    # fmt: on
