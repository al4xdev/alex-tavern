from dataclasses import dataclass

from ....state.extensions import PluginDocuments
from ...checkpoint.contracts import PluginDelta


@dataclass(frozen=True, repr=False)
class Input:
    before: PluginDocuments
    after: PluginDocuments


type Output = list[PluginDelta]
