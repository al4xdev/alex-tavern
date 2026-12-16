from typing import Literal

from ..application.encode.contracts import Output as ApplicationFields
from ..providers.contracts import ProviderId
from .provider.contracts import PublicProviderDocument


class Output(ApplicationFields):
    """Existing flat schema2 owner wire shape, not a model context or private config."""

    schema_version: Literal[2]
    active_provider: ProviderId
    providers: dict[ProviderId, PublicProviderDocument]
