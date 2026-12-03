from dataclasses import dataclass, field

from ...target.contracts import ApiBase


@dataclass(frozen=True)
class Cloud:
    allowed_hosts: tuple[str, ...]


@dataclass(frozen=True)
class Local:
    pass


@dataclass(frozen=True)
class Input:
    api_base: ApiBase = field(repr=False)
    policy: Cloud | Local


class EndpointError(ValueError):
    def __init__(self) -> None:
        super().__init__("Provider endpoint rejected")
