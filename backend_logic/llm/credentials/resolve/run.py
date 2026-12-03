import httpx

from ...target.contracts import TargetConfiguration
from ..contracts import Credentials, Resolver
from .pipeline import Pipe


async def run(
    initial: TargetConfiguration,
    *,
    resolver: Resolver,
    client: httpx.AsyncClient,
    rejected: Credentials | None,
) -> Credentials:
    pipe = Pipe.get(initial)
    await pipe.resolve_once(resolver=resolver, client=client, rejected=rejected)
    return pipe.materialize()
