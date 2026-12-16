from backend_logic.roles.historian.prompt.contracts import Event


def run(events: tuple[Event, ...]) -> tuple[Event, ...]:
    """Public history only: thoughts and every audience-limited record are dropped.

    A record with any audience (whisper, zone, cluster) was not perceived by everyone
    present, so it is not public history. Shared by the Historian prompt and by the
    compaction progress, which announces a model unit only when something survives.
    """
    return tuple(
        event for event in events if event.content_type != "thought" and event.audience is None
    )
