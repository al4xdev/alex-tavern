"""The store's process-local lock: one lifecycle operation at a time, reads included.

Re-entrant, because an Experience activation installs and activates through the same runs.
Process-local under the supported single-process deployment, like the journal lock.
"""

import threading

STORE_LOCK = threading.RLock()
