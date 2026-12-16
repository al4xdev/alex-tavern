from typing import Self

from ..hearing import run as hearing
from ..hearing.contracts import Input as HearingInput
from .container import Container
from .contracts import Audience, Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_candidates(self) -> Self:
        """Require input, registered nonreserved author or fixed ValueError.

        Others = registered present actors except author/Player, set semantics.
        No requirement that author itself be present (source record scoper).
        Do not reinterpret requested audience, mutate scene/cast, infer control or I/O.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Audience requires input before preparing candidates")
        if initial.author in {"Player", "Narrator"} or initial.author not in initial.cast:
            raise ValueError("Audience requires a registered nonreserved author")
        self.container.others = {
            actor
            for actor in initial.cast
            if actor in initial.scene.present_characters
            and actor != initial.author
            and actor != "Player"
        }
        return self

    def assess_hearers(self) -> Self:
        initial, others = self.container.input, self.container.others
        if initial is None or others is None:
            raise RuntimeError("Audience requires prepared candidates")
        self.container.eligible = {
            actor
            for actor in others
            if hearing.run(
                HearingInput(initial.scene.zones, initial.scene.positions, actor, initial.author)
            )
        }
        return self

    def scope(self) -> Self:
        """Exact existing input.records policy, now shared by actual consumers.

        Require input/others/eligible. No zones => requested tuple/order untouched.
        With zones public None stays None iff ALL others eligible, else sorted eligible
        tuple (possibly empty). Explicit requested => sorted intersection with eligible
        plus author; never add an unsupplied actor. Origin whisper iff requested notNone,
        otherwise zone. No authoritative cluster/event bypass. Set immutable Audience.
        """
        initial, others, eligible = (
            self.container.input,
            self.container.others,
            self.container.eligible,
        )
        if initial is None or others is None or eligible is None:
            raise RuntimeError("Audience scoping requires candidates and assessed hearers")
        recipients = initial.requested
        if initial.scene.zones:
            if initial.requested is None:
                if eligible != others:
                    recipients = tuple(sorted(eligible))
            else:
                recipients = tuple(sorted(set(initial.requested) & (eligible | {initial.author})))
        self.container.audience = Audience(
            recipients, "whisper" if initial.requested is not None else "zone"
        )
        return self

    def materialize(self) -> Audience:
        if self.container.audience is None:
            raise RuntimeError("Audience requires completed scoping")
        return self.container.audience
