from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from backend_logic.runtime.config.providers.contracts import ProviderId

from ..target.contracts import TargetConfiguration


@dataclass(frozen=True)
class Credentials:
    headers: Mapping[str, str] = field(repr=False)
    sensitive_values: tuple[str, ...] = field(repr=False)
    refreshable: bool


class CredentialRejectedError(ValueError):
    """Prerequisite/catalog rejection, before generation; preserve redaction material.

    The future call owner applies the SAME bounded refresh budget to prerequisite
    rejection and generation401. This exception does not authorize any retry here.
    """

    def __init__(self, credentials: Credentials) -> None:
        super().__init__("Provider credential rejected during preparation")
        self.credentials = credentials


class ResolutionError(RuntimeError):
    """Fixed outward message only; private context must never be exported by diagnostics."""

    def __init__(self) -> None:
        super().__init__("Provider credential resolution failed")


class Resolver(Protocol):
    @property
    def name(self) -> ProviderId: ...

    async def resolve(
        self,
        initial: TargetConfiguration,
        *,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Credentials:
        """Authorize EFFECTIVE target; no generation dispatch or hidden refresh/retry loop.

        May perform provider-owned grant/catalog I/O through the explicit owner client.
        Preserve configuration, use target.model/api_base/thinking, and report all
        sensitive values required for diagnostics. None means first resolution;
        rejected material identifies exactly the generation being replaced.
        """
        ...
