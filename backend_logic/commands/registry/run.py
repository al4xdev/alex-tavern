from ..contracts import Command


def run() -> tuple[Command, ...]:
    """Backend command seam: the core contributes none; plugins wrap this run to add theirs.

    A wrapper appends its commands to what `original_run()` returns, so the order is plan
    order (required plugins first). `catalog` admits the collected tuple.
    """
    return ()
