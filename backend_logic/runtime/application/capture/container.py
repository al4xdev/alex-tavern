from dataclasses import dataclass

from ...config.active.request.contracts import RequestDefaults
from ..contracts import ConfigurationBinding, RuntimeState


@dataclass
class Container:
    runtime: RuntimeState | None = None
    source: ConfigurationBinding | None = None
    defaults: RequestDefaults | None = None
