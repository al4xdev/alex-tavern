from copy import deepcopy
from typing import Self

from ..application.encode import run as application
from ..contracts import ConfigError, Configuration
from ..providers.contracts import ProviderId, ProviderRecord
from .container import Container
from .contracts import Output
from .provider import run as projecting
from .scan import exposes


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Configuration) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def encode_application(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("public application encoding requires admitted configuration")
        self.container.application = application.run(self.container.input.application)
        return self

    def project_provider(self, *, name: ProviderId, record: ProviderRecord) -> Self:
        if name != record.name:
            raise ConfigError("invalid_provider", name)
        self.container.providers[name] = projecting.run(record)
        return self

    def compose(self) -> Self:
        """Require every input provider projected, application fields and active membership.

        Build detached flat schema2 wire data; do not retain private objects. This is
        not yet an admitted public result: cross-provider/application leakage remains possible.
        """
        # Recomposition must not reuse an admission of an earlier document.
        self.container.public_admitted = None
        self.container.document = None
        if self.container.input is None or self.container.application is None:
            raise RuntimeError("public composition requires configuration and application fields")
        if self.container.providers.keys() != self.container.input.providers.keys():
            raise RuntimeError("public composition requires exactly the configured providers")
        if self.container.input.active_provider not in self.container.providers:
            raise ConfigError("unknown_provider", self.container.input.active_provider)
        self.container.document = {
            **self.container.application,
            "schema_version": self.container.input.schema_version,
            "active_provider": self.container.input.active_provider,
            "providers": deepcopy(self.container.providers),
        }
        return self

    def verify_public(self) -> Self:
        """Check ALL known secrets against the WHOLE composed wire document.

        Implemented by owner-wave decision (literal rejection, see scan.py). Local
        guards cannot detect another provider's secret in extension metadata or
        application text. Reject known nonempty secret text in strings/keys, including
        embedded occurrences, with safe ConfigError. Coincidental public text can be
        rejected; this is not a plugin sandbox. Set public_admitted only on success.
        """
        configuration, document = self.container.input, self.container.document
        if configuration is None or document is None:
            raise RuntimeError("public verification requires a composed document")
        self.container.public_admitted = None
        secret_texts = frozenset(
            secret.value
            for record in configuration.providers.values()
            for secret in record.secrets.values()
            if secret.value
        )
        # Names stay per provider: another adapter may legitimately expose a public
        # field spelled like this provider's secret name; secret TEXT never.
        for name, record in configuration.providers.items():
            if exposes(
                document["providers"][name],
                secret_names=frozenset(record.secrets),
                secret_texts=secret_texts,
            ):
                raise ConfigError("unsafe_public_projection", name)
        # Application fields are typed scalars; only `language` is free text.
        if exposes(document["language"], secret_names=frozenset(), secret_texts=secret_texts):
            raise ConfigError("unsafe_public_projection")
        self.container.public_admitted = True
        return self

    def materialize(self) -> Output:
        """Require public_admitted and complete document before returning any public view.

        Provider fragments alone are not permission to publish a complete config.
        """
        if self.container.public_admitted is not True or self.container.document is None:
            raise RuntimeError("public output requires verified complete configuration")
        return deepcopy(self.container.document)
