from ...providers.contracts import ProviderRecord
from .contracts import PrivateProviderDocument
from .pipeline import Pipe


def run(initial: ProviderRecord) -> PrivateProviderDocument:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .encode_common()
                    .encode_extension()
                        .admit_extension()
                            .encode_secrets()
                                .materialize()
    )
    # fmt: on
