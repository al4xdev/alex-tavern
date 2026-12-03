from typing import Self

from ..contracts import ActiveConfiguration
from ..snapshot import run as snapshotting
from .container import Container
from .contracts import RequestDefaults


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: ActiveConfiguration) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def snapshot_configuration(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("request defaults require active configuration")
        self.container.snapshot = snapshotting.run(self.container.input)
        return self

    def materialize(self) -> RequestDefaults:
        """Require independent per-call snapshot, with full private provider/application data.

        Preserve configured model/endpoint/thinking; no override, credential resolution,
        grant validation, serialization, model call or public/model-context projection.
        Brand only the completed copy; later request work may not mutate active config.
        """
        if self.container.snapshot is None:
            raise RuntimeError("request defaults require completed snapshot")
        return RequestDefaults(self.container.snapshot)
