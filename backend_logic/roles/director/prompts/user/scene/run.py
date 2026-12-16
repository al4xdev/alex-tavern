from .contracts import Input, UserScene
from .pipeline import Pipe


def run(initial: Input) -> UserScene:
    return Pipe.get(initial).render_scene().render_physical().render_moods().materialize()
