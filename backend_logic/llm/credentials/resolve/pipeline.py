from typing import Self

import httpx

from ...target.contracts import TargetConfiguration, TargetError
from ..contracts import CredentialRejectedError, Credentials, ResolutionError, Resolver
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: TargetConfiguration) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    async def resolve_once(
        self,
        *,
        resolver: Resolver,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Self:
        if self.container.input is None:
            raise RuntimeError("credential resolution requires effective target")
        if resolver.name != self.container.input.target.provider:
            raise TargetError("provider_mismatch")
        try:
            self.container.credentials = await resolver.resolve(
                self.container.input, client=client, rejected=rejected
            )
        except CredentialRejectedError:
            raise
        except Exception:
            # CancelledError is not swallowed; source OAuth exceptions may contain grants.
            raise ResolutionError() from None
        return self

    def materialize(self) -> Credentials:
        """Require completed material; expose only server-internal credential result.

        Preserve rejected-generation provenance at caller; no implicit retry or header
        fallback, logging, generation dispatch, or claim that arbitrary reprs are safe.
        """
        credentials = self.container.credentials
        if credentials is None:
            raise RuntimeError("credential resolution requires completed material")
        return credentials
