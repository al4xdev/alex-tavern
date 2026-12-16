import re
from typing import Self

from ...perspective import PersonView
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_view(self) -> Self:
        """Require input/registered viewer; copy identity entries, initialize text.

        Source reader_state58–77 consumers: prose uses (None, known_name or
        reference); label uses (known_name or reference, reference). Preserve
        source_turn and mapping order. Prose requires a PersonView for every other
        declared actor before any container writes, including for empty text.
        Label accepts partial identities because its text is already authorized and
        viewer-labelled, not canonical world prose. Reject every other mode.
        No caller-map mutation or memories. Empty text is valid after these checks.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Identity text input is required")
        if initial.viewer_id in {"Player", "Narrator"} or (
            initial.viewer_id not in initial.canonical_names
        ):
            raise ValueError("Identity viewer must be a registered non-reserved actor")
        if initial.mode not in {"prose", "label", "unledgered"}:
            raise ValueError("Unknown identity projection mode")
        if initial.mode == "unledgered" and initial.people:
            raise ValueError("Unledgered projection cannot receive identity entries")
        if initial.mode == "prose" and any(
            subject_id != initial.viewer_id and subject_id not in initial.people
            for subject_id in initial.canonical_names
        ):
            raise ValueError("Prose requires a PersonView for every other declared actor")
        self.container.people = {}
        for subject_id, view in initial.people.items():
            if initial.mode == "prose":
                copied = PersonView(None, view.known_name or view.reference, view.source_turn)
            else:
                copied = PersonView(
                    view.known_name or view.reference, view.reference, view.source_turn
                )
            self.container.people[subject_id] = copied
        self.container.projected = initial.text
        self.container.confirmed = False
        return self

    def replace_people(self) -> Self:
        """Require prepared input/people/text. Source perspective419–428.

        In entry order, skip subjects outside canonical_names. Replace whole-word
        escaped actor ID case-sensitively with known_name or reference; when
        known_name is None replace escaped canonical name with reference,
        case-insensitively, only when neither adjacent character is a Unicode word
        character. This explicitly corrects source boundaries for punctuation-bearing
        names, not literal source parity. Preserve source sequential replacement semantics.
        Replacement values are LITERAL text (callable re.sub), not backreferences.
        This lexical mechanism is not authority to disclose any original content.
        """
        initial = self.container.input
        people = self.container.people
        projected = self.container.projected
        if initial is None or people is None or projected is None:
            raise RuntimeError("Identity view must be prepared before replacing people")
        for subject_id, view in people.items():
            if subject_id not in initial.canonical_names:
                continue

            def literal(
                _match: re.Match[str], value: str = view.known_name or view.reference
            ) -> str:
                return value

            projected = re.sub(rf"\b{re.escape(subject_id)}\b", literal, projected)
            if view.known_name is None:
                canonical = initial.canonical_names[subject_id]
                projected = re.sub(
                    rf"(?<!\w){re.escape(canonical)}(?!\w)",
                    literal,
                    projected,
                    flags=re.IGNORECASE,
                )
        self.container.projected = projected
        return self

    def replace_uncovered_ids(self) -> Self:
        """Require input/people/text. Source perspective429–436.

        Iterate canonical_names in order. Remaining whole-word IDs become the
        viewer's own canonical name for self; otherwise 'an unfamiliar person'.
        Never disclose another canonical name merely because an ID was mentioned.
        Preserve non-ID tokens, whitespace and punctuation. No generic C-number regex.
        """
        initial = self.container.input
        projected = self.container.projected
        if initial is None or self.container.people is None or projected is None:
            raise RuntimeError("Identity view must be prepared before replacing uncovered IDs")
        for subject_id, canonical in initial.canonical_names.items():
            replacement = canonical if subject_id == initial.viewer_id else "an unfamiliar person"

            def literal(_match: re.Match[str], value: str = replacement) -> str:
                return value

            projected = re.sub(rf"\b{re.escape(subject_id)}\b", literal, projected)
        self.container.projected = projected
        return self

    def confirm_projection(self) -> Self:
        """Fail if any declared cast ID remains as a whole-word token; set confirmed.

        Explicit fail-closed guard against malformed references reintroducing an ID
        after its replacement pass. Not an unbounded retry or a new visibility gate.
        Scope is declared identities, not a claim to recognize every arbitrary token.
        """
        initial = self.container.input
        projected = self.container.projected
        if initial is None or self.container.people is None or projected is None:
            raise RuntimeError("Identity view must be prepared before confirming projection")
        self.container.confirmed = False
        if any(
            re.search(rf"\b{re.escape(subject_id)}\b", projected)
            for subject_id in initial.canonical_names
        ):
            raise ValueError("Identity projection contains a declared actor ID")
        self.container.confirmed = True
        return self

    def materialize(self) -> str:
        if self.container.projected is None or not self.container.confirmed:
            raise RuntimeError("Identity text projection has not completed")
        return self.container.projected
