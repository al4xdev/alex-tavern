from .contracts import Input, Outcome
from .pipeline import Pipe


def run(initial: Input) -> Outcome:
    """Boot plugins into this process (plugins2.md section 3, "Boot and restart").

    Process-wide and irreversible: installs the finder and imports every target. Call once,
    before importing anything an active plugin may inject into.
    """
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .read_pointers()
                .read_blame()
            .admit_packages()
                .exclude_blamed()
                    .order_plugins()
                        .plan_injection()
            .configure_space()
            .extend_import_path()
            .install_finder()
                .import_targets()
    )
    if pipe.import_failed():
        return (
            pipe.record_blame()
                .journal_boot()
            .materialize()
        )
    return (
        pipe.materialize_settings()
            .journal_boot()
        .materialize()
    )
    # fmt: on
