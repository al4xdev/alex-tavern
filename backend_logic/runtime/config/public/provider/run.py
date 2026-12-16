from ...providers.contracts import ProviderRecord
from .contracts import PublicProviderDocument
from .pipeline import Pipe


def run(initial: ProviderRecord) -> PublicProviderDocument:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .identify_secrets()
                    .encode_common()
                        .encode_extension()
                            .admit_extension()
                                .encode_presence(suffix="_configured")
                                    .compose()
                                        .verify_public()
                                            .materialize()
    )
    # fmt: on
