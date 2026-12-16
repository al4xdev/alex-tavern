from .state.contracts import SessionId


class SessionNotFoundError(LookupError):
    def __init__(self, session_id: SessionId) -> None:
        self.session_id = session_id
        super().__init__(f"Session {session_id} not found")


class PresenceRevisionConflictError(ValueError):
    def __init__(self) -> None:
        super().__init__(
            "Session was modified concurrently; reload and retry with the current revision."
        )


class PresentationUnavailableError(LookupError):
    pass


class ConversationAlreadyStartedError(LookupError):
    def __init__(self) -> None:
        super().__init__("Opening suggestions are available only before the first turn.")
