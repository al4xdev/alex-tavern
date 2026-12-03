from copy import deepcopy
from typing import Literal, Self

from backend_logic.storage.files import JsonValue

from ..application import run as application
from ..contracts import ConfigError, Configuration
from ..providers.admit import run as admitting
from ..providers.admit.contracts import Input as ProviderInput
from ..providers.contracts import ProviderSpec, Registry
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: JsonValue) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def require_object(self) -> Self:
        """Require object; retain detached ingress for both admission children."""
        initial = self.container.input
        if not isinstance(initial, dict):
            raise ConfigError("invalid_document")
        self.container.document = deepcopy(initial)
        return self

    def read_application(self) -> Self:
        if self.container.document is None:
            raise RuntimeError("application admission requires config object")
        self.container.application = application.run(self.container.document)
        return self

    def resolve_registry(self, *, registry: Registry) -> Self:
        """Require application admission; set provider_documents and admitted active_provider.

        Registry identities must be unique/nonempty, providers must be an object and
        active_provider must be a registered string. No default active provider on read.
        Unknown submitted inactive provider rows are omitted as in the source, not loaded.
        """
        document = self.container.document
        if document is None or self.container.application is None:
            raise RuntimeError("registry resolution requires application admission")
        names = tuple(spec.name for spec in registry.entries)
        if any(not name for name in names) or len(set(names)) != len(names):
            raise ConfigError("invalid_registry")
        active = document.get("active_provider")
        if not isinstance(active, str) or active not in names:
            raise ConfigError(
                "unknown_provider", message=f"active_provider must be one of {list(names)}"
            )
        providers = document.get("providers")
        if not isinstance(providers, dict):
            raise ConfigError("invalid_document", message="providers must be an object")
        self.container.provider_documents = {
            name: providers[name] for name in names if name in providers
        }
        self.container.active_provider = next(name for name in names if name == active)
        return self

    def admit_provider(self, *, spec: ProviderSpec) -> Self:
        if self.container.provider_documents is None or self.container.active_provider is None:
            raise RuntimeError("provider admission requires resolved registry and raw documents")
        if spec.name in self.container.provider_documents:
            candidate = self.container.provider_documents[spec.name]
        else:
            candidate = spec.default_document()
        record = admitting.run(ProviderInput(spec.name, candidate), spec=spec)
        if record.name != spec.name:
            raise ConfigError("invalid_provider", spec.name)
        self.container.providers[spec.name] = record
        return self

    def admit_active_secrets(self, *, registry: Registry) -> Self:
        """Require every registered provider admitted; check selected provider's declared secrets.

        Only requires_secret_when_active gates nonempty secrets. OAuth may be configured
        while disconnected; do not resolve grants or treat config admission as authentication.
        Set active_secrets_admitted only on success. No write/runtime mutation here.
        """
        self.container.active_secrets_admitted = None
        active = self.container.active_provider
        if self.container.provider_documents is None or active is None:
            raise RuntimeError("active secret admission requires resolved registry")
        names = {spec.name for spec in registry.entries}
        if set(self.container.providers) != names or active not in names:
            raise RuntimeError("active secret admission requires complete registry coverage")
        for name, record in self.container.providers.items():
            if record.name != name:
                raise ConfigError("invalid_provider", name)
        spec = next(spec for spec in registry.entries if spec.name == active)
        record = self.container.providers[active]
        if spec.requires_secret_when_active:
            for key in spec.secret_fields:
                secret = record.secrets.get(key)
                if secret is None or not secret.value:
                    raise ConfigError(
                        "active_secret_required",
                        active,
                        f"{active} requires its secret fields before it can be activated",
                    )
        self.container.active_secrets_admitted = True
        return self

    def materialize(self, *, schema_version: Literal[2]) -> Configuration:
        """Require complete registry coverage, active membership and active-secret admission."""
        if (
            self.container.document is None
            or self.container.application is None
            or self.container.provider_documents is None
            or self.container.active_provider is None
            or self.container.active_secrets_admitted is not True
        ):
            raise RuntimeError("config output requires application and provider admission")
        if self.container.active_provider not in self.container.providers:
            raise RuntimeError("config output requires admitted active provider")
        return Configuration(
            schema_version,
            self.container.application,
            self.container.active_provider,
            self.container.providers,
        )
