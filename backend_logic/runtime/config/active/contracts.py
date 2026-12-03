from dataclasses import dataclass, field

from ..application.contracts import ApplicationSettings
from ..providers.contracts import ProviderRecord


@dataclass
class ActiveConfiguration:
    """Selected private configuration, not public/model context or live authentication.

    The type does not prove ownership/isolation. Public select/snapshot runs return
    detached values; a borrowed selection may exist only inside their composition.
    No unselected provider data belongs here. Owners keep inputs stable while copying.
    """

    application: ApplicationSettings
    provider: ProviderRecord = field(repr=False)
