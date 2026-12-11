"""The journal's process-local lock: complete lines only, for appends and reads alike."""

import threading

JOURNAL_LOCK = threading.Lock()
