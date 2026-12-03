from _thread import RLock
from dataclasses import dataclass

import httpx

from backend_logic.llm.evidence.contracts import Sink
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..bootstrap.experience.contracts import Output as ExperienceOutput
from ..config.load.contracts import Output as LoadedConfiguration
from ..providers.contracts import Registry
from .contracts import ConfigurationBinding, Input, Plugins, RuntimeState


@dataclass
class Container:
    input: Input | None = None
    store: FileStore | None = None
    locks: LockRegistry | None = None
    config_lock: RLock | None = None
    experience: ExperienceOutput | None = None
    plugins: Plugins | None = None
    registry: Registry | None = None
    loaded: LoadedConfiguration | None = None
    binding: ConfigurationBinding | None = None
    client: httpx.AsyncClient | None = None
    sink: Sink | None = None
    runtime: RuntimeState | None = None
    host_bound: bool = False
