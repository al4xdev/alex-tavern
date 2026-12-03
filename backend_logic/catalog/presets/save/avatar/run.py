from ...contracts import AvatarDefinition, StoredAvatar
from .pipeline import Pipe


def run(initial: AvatarDefinition) -> StoredAvatar:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .decode_base64(validate=True)
                    .inspect_container(max_bytes=256 * 1024)
                        .admit_dimensions(width=256, height=256)
                            .fingerprint(algorithm="sha256")
                                .materialize()
    )
    # fmt: on
