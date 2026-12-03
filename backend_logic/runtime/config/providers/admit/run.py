from ..contracts import ProviderRecord, ProviderSpec
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input, *, spec: ProviderSpec) -> ProviderRecord:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .require_object(spec=spec)
                    .read_common(model_required=spec.model_required)
                        .validate_endpoint(spec=spec)
                            .admit_extension(spec=spec)
                                .confirm_extension(secret_fields=spec.secret_fields)
                                    .read_secrets(fields=spec.secret_fields)
                                        .materialize()
    )
    # fmt: on
