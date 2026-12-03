from math import isfinite
from typing import Self

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.identity.text import run as projecting
from backend_logic.world.characters.identity.text.contracts import Input as TextInput
from backend_logic.world.characters.perspective import PersonView
from backend_logic.world.scene.audience import run as scoping
from backend_logic.world.scene.audience.contracts import Input as AudienceInput
from backend_logic.world.scene.hearing import run as hearing
from backend_logic.world.scene.hearing.contracts import Input as HearingInput

from .container import Container
from .contracts import Input, Output, Stance, Trust, View, Warmth


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_view(self) -> Self:
        """Require input; registered nonreserved viewer and outgoing requested IDs.

        Explicit recipients must be registered and present OR viewer. Reject invalid
        input with fixed ValueError, not silently public. Empty/None remain distinct.
        Detach names and ONLY other declared PersonViews (new records); fill missing
        with PersonView(None,'an unfamiliar person',0), ignoring self/unknown views.
        No mutation or inspection of dyads, bodies, facts, control, other memories.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Social preparation requires input")
        viewer, names = initial.viewer_id, initial.canonical_names
        if viewer in {"Player", "Narrator"} or viewer not in names:
            raise ValueError("Invalid social view input")
        if initial.requested_audience is not None:
            for actor in initial.requested_audience:
                if (
                    actor in {"Player", "Narrator"}
                    or actor not in names
                    or (actor != viewer and actor not in initial.scene.present_characters)
                ):
                    raise ValueError("Invalid social view input")
        people: dict[ActorId, PersonView] = {}
        for actor in names:
            if actor == viewer:
                continue
            existing = initial.people.get(actor)
            people[actor] = (
                PersonView(existing.known_name, existing.reference, existing.source_turn)
                if existing is not None
                else PersonView(None, "an unfamiliar person", 0)
            )
        self.container.names = dict(names)
        self.container.people = people
        return self

    def perceive_others(self) -> Self:
        initial, names = self.container.input, self.container.names
        if initial is None or names is None:
            raise RuntimeError("Social perception requires a prepared view")
        others: list[ActorId] = []
        for actor in initial.scene.present_characters:
            if actor == "Player" or actor == initial.viewer_id or actor not in names:
                continue
            if hearing.run(
                HearingInput(initial.scene.zones, initial.scene.positions, initial.viewer_id, actor)
            ):
                others.append(actor)
        self.container.others = others
        return self

    def scope_reply(self) -> Self:
        initial, names = self.container.input, self.container.names
        if initial is None or names is None:
            raise RuntimeError("Social reply requires a prepared view")
        self.container.audience = scoping.run(
            AudienceInput(
                initial.scene, tuple(names), initial.viewer_id, initial.requested_audience
            )
        )
        return self

    def project_labels(self) -> Self:
        initial, names, people, others, audience = (
            self.container.input,
            self.container.names,
            self.container.people,
            self.container.others,
            self.container.audience,
        )
        if initial is None or names is None or people is None or others is None or audience is None:
            raise RuntimeError("Social labels require perceived actors and scoped reply")
        needed = set(others)
        if audience.origin == "whisper" and audience.recipients is not None:
            needed.update(audience.recipients)
        labels: dict[ActorId, str] = {}
        for actor in names:
            if actor == initial.viewer_id or actor not in needed:
                continue
            view = people[actor]
            labels[actor] = projecting.run(
                TextInput(
                    view.known_name or view.reference, names, people, initial.viewer_id, "label"
                )
            )
        self.container.labels = labels
        return self

    def project_stances(self) -> Self:
        """Require input/others/labels. Inspect ONLY perceivable outgoing dyads.

        Preserve others order. Missing/empty axes produce no Stance, not fake neutral.
        Only trust/warmth supported; visible unknown axis fails fixed ValueError BEFORE
        rendering (source dyad_bands also fails, rather than ignore it). Only value is
        read, never baseline/gravity. Reject bool/nonfinite/out-of-[0,1] value explicitly:
        stronger declared canonical admission than old permissive float helper probes.
        Five source bands at .15/.35/.65/.85, upper band inclusive. None for missing axis.
        Typed Trust/Warmth values only; no numbers/IDs in the projected Stance tuple.
        """
        initial, others, labels = (
            self.container.input,
            self.container.others,
            self.container.labels,
        )
        if initial is None or others is None or labels is None:
            raise RuntimeError("Social stances require perceived actors and projected labels")
        trust_bands: tuple[Trust, ...] = (
            "desconfiado",
            "cauteloso",
            "neutro",
            "confiante",
            "devotado",
        )
        warmth_bands: tuple[Warmth, ...] = ("hostil", "frio", "neutro", "caloroso", "afetuoso")
        stances: list[Stance] = []
        for actor in others:
            axes = initial.dyads.get(actor, {})
            if not axes:
                continue
            trust: Trust | None = None
            warmth: Warmth | None = None
            for axis, disposition in axes.items():
                if axis not in {"trust", "warmth"}:
                    raise ValueError("Invalid social disposition axis")
                value = disposition.value
                if isinstance(value, bool) or not 0.0 <= value <= 1.0 or not isfinite(value):
                    raise ValueError("Invalid social disposition value")
                index = sum(value >= edge for edge in (0.15, 0.35, 0.65, 0.85))
                if axis == "trust":
                    trust = trust_bands[index]
                else:
                    warmth = warmth_bands[index]
            stances.append(Stance(labels[actor], trust, warmth))
        self.container.stances = tuple(stances)
        return self

    def assemble_view(self) -> Self:
        """Require input/names/others/audience/labels/stances, including valid empties.

        Perceivable labels in source presence order, no dedupe. Confidants None for
        zone/public; whisper tuple of actual scoped recipients excluding viewer, in
        canonical CAST order, with stable label dedupe as source (not control/request
        order). Empty stays empty; never fabricate 'your confidant' or add an author.
        Return View only qualitative labels; private Audience remains separate.
        """
        initial, names, others, audience, labels, stances = (
            self.container.input,
            self.container.names,
            self.container.others,
            self.container.audience,
            self.container.labels,
            self.container.stances,
        )
        if (
            initial is None
            or names is None
            or others is None
            or audience is None
            or labels is None
            or stances is None
        ):
            raise RuntimeError("Social assembly requires scoped labels and stances")
        confidants: tuple[str, ...] | None = None
        if audience.origin == "whisper":
            if audience.recipients is None:
                raise RuntimeError("Social whisper requires explicit scoped recipients")
            ordered: list[str] = []
            for actor in names:
                if actor == initial.viewer_id or actor not in audience.recipients:
                    continue
                label = labels[actor]
                if label not in ordered:
                    ordered.append(label)
            confidants = tuple(ordered)
        self.container.view = View(tuple(labels[actor] for actor in others), stances, confidants)
        return self

    def materialize(self) -> Output:
        view, audience = self.container.view, self.container.audience
        if view is None or audience is None:
            raise RuntimeError("Social context requires view and private audience")
        return Output(view, audience)
