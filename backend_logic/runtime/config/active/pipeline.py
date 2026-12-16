from typing import Self

from ..contracts import ConfigError, Configuration
from .container import Container
from .contracts import ActiveConfiguration
from .snapshot import run as snapshotting


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Configuration) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_provider(self) -> Self:
        """Require admitted config stable for this operation; select exactly active_provider.

        Missing selection fails unknown_provider; map-key/record-name mismatch fails
        invalid_provider. No first-provider fallback, default documents, revalidation,
        public encoding, file/network/auth access or mutation. The internal selection
        borrows application/provider references only until the snapshot child returns.
        """
        current = self.container.input
        if current is None:
            raise RuntimeError("active selection requires admitted configuration")
        provider = current.providers.get(current.active_provider)
        if provider is None:
            raise ConfigError("unknown_provider")
        if provider.name != current.active_provider:
            raise ConfigError("invalid_provider", current.active_provider)
        self.container.selection = ActiveConfiguration(current.application, provider)
        return self

    def snapshot_configuration(self) -> Self:
        if self.container.selection is None:
            raise RuntimeError("active snapshot requires selected provider")
        self.container.snapshot = snapshotting.run(self.container.selection)
        return self

    def materialize(self) -> ActiveConfiguration:
        """Require completed detached snapshot; do not return the borrowed selection.

        Preserve every application/common/secret/extension field without flattening
        or including inactive providers. No claim that OAuth is connected or model ready.
        """
        snapshot = self.container.snapshot
        if snapshot is None:
            raise RuntimeError("active result requires completed snapshot")
        if snapshot is self.container.selection:
            raise RuntimeError("active result cannot return borrowed selection")
        return snapshot
