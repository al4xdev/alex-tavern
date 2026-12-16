from ..contracts import Batch
from .pipeline import Pipe


async def run(initial: Batch) -> dict[str, str]:
    """`initial.texts` with every non-blank text translated (cached ones from storage).

    Runs inside a session operation that has loaded its session (scope plugin). A batch
    with nothing but blank texts touches neither the cache nor the model. Only history and
    state reads may leave some texts untranslated (lazy limit). Any scope, cache, model or
    admission failure propagates and nothing is stored.
    """
    if not any(text.strip() for text in initial.texts.values()):
        return dict(initial.texts)
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .admit_scope()
                .key()
                    .load()
                        .select_missing()
                            .chunk()
    )
    # fmt: on
    await pipe.ask()
    return pipe.save().materialize()
