from collections.abc import Mapping
from pathlib import Path

from backend_logic.plugins.boot.blame.codec import decode
from backend_logic.plugins.boot.blame.contracts import BLAME_PATH, BlameEntry
from backend_logic.plugins.boot.pointers.contracts import ActivationFingerprint
from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import FileStore


def run(initial: ActivationFingerprint, *, data_root: Path) -> Mapping[PluginId, BlameEntry]:
    """Blamed plugins of this fingerprint; none when absent, stale or not a blame record.

    A damaged record is not trusted (it is boot's own crash-recovery file): the plugin that
    crashed boot crashes the next eager import again and is blamed into a fresh record.
    """
    try:
        document = FileStore(data_root).read_json(BLAME_PATH)
    except FileNotFoundError:
        return {}
    except ValueError:
        return {}
    record = decode(document)
    if record is None or record.fingerprint != initial:
        return {}
    return dict(record.blamed)
