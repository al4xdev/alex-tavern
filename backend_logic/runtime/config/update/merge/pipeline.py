from copy import deepcopy
from typing import Self

from ...providers.contracts import ProviderSpec, Registry
from .container import Container
from .contracts import Input, UpdateCandidate


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def detach_submission(self) -> Self:
        """Require current canonical config plus submitted object; copy only the submission.

        Do not seed missing application/provider fields from current config. Raw JSON
        is ingress here; the subsequent save owns full semantic admission.
        """
        if self.container.input is None:
            raise RuntimeError("config merge requires current config and submission")
        self.container.document = deepcopy(self.container.input.submission)
        self.container.schema_assigned = None
        self.container.visited.clear()
        return self

    def use_server_schema(self) -> Self:
        """Require input/document; assign current.schema_version, ignoring browser version.

        Missing, noninteger or future submitted schema is not a migration request.
        Set schema_assigned only after this server-owned field is set.
        """
        if self.container.input is None or self.container.document is None:
            raise RuntimeError("config merge schema requires detached submission")
        self.container.document["schema_version"] = self.container.input.current.schema_version
        self.container.schema_assigned = True
        return self

    def preserve_provider_secrets(self, *, spec: ProviderSpec) -> Self:
        """Require current config from the same stable registry and assigned schema.

        If submitted providers or this provider row is not an object, leave it alone
        for save admission (missing row may use adapter defaults there). DO NOT restore
        a missing whole provider row. Inside an object row, a declared secret that is
        absent, nonstring or whitespace-only retains current private value. A nonblank
        string stays submitted; admission later trims it. Do not retain unrelated fields.
        Record this provider as visited even when its row is skipped; never log values.
        """
        if (
            self.container.input is None
            or self.container.document is None
            or self.container.schema_assigned is not True
        ):
            raise RuntimeError("config merge secrets require detached submission and server schema")
        providers = self.container.document.get("providers")
        if isinstance(providers, dict):
            row = providers.get(spec.name)
            if isinstance(row, dict):
                current = self.container.input.current.providers.get(spec.name)
                if current is None or current.name != spec.name:
                    raise RuntimeError(
                        "config merge requires current provider from stable registry"
                    )
                for name in spec.secret_fields:
                    value = row.get(name)
                    if not isinstance(value, str) or not value.strip():
                        secret = current.secrets.get(name)
                        if secret is None:
                            raise RuntimeError("config merge requires current declared secret")
                        row[name] = secret.value
        self.container.visited.add(spec.name)
        return self

    def materialize(self, *, registry: Registry) -> UpdateCandidate:
        """Require detached document, server schema and all registry entries visited.

        Return the sensitive candidate, not proof of endpoint/secret/full-config admission.
        Do not mutate the current record, snapshot, or caller's request.
        """
        if self.container.document is None or self.container.schema_assigned is not True:
            raise RuntimeError("config merge result requires detached submission and server schema")
        if self.container.visited != {spec.name for spec in registry.entries}:
            raise RuntimeError("config merge result requires all registry providers visited")
        return UpdateCandidate(self.container.document)
