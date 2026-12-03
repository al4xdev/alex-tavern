import re
from typing import Self

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.identity.text import run as projecting
from backend_logic.world.characters.identity.text.contracts import Input as TextInput
from backend_logic.world.characters.perspective import PersonView

from .container import Container
from .contracts import HistoryText, Input, ProjectedRow, VisibleRow


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_view(self) -> Self:
        """Require input/registered nonreserved viewer and valid history timeline.

        Positive nonbool output_tokens and optional positive nonbool context_max.
        Copy names; copy ONLY other declared actors' PersonViews, completing missing
        identities as (None,'an unfamiliar person',0). Never copy another canonical
        name into that fallback; ignore caller self/unknown views, don't mutate input.
        No state/control, scenes, body, other minds or private undo inspection.
        Set names/people only after validation; fixed ValueError on invalid input.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Character history requires input before preparing its view")
        if (
            initial.viewer_id in {"Player", "Narrator"}
            or initial.viewer_id not in initial.canonical_names
            or type(initial.output_tokens) is not int
            or initial.output_tokens <= 0
            or (
                initial.context_max is not None
                and (type(initial.context_max) is not int or initial.context_max <= 0)
            )
        ):
            raise ValueError("Invalid character history input")
        try:
            initial.history.validate()
        except ValueError:
            raise ValueError("Invalid character history input") from None
        names = dict(initial.canonical_names)
        people: dict[ActorId, PersonView] = {}
        for actor in names:
            if actor == initial.viewer_id or initial.people is None:
                continue
            view = initial.people.get(actor)
            people[actor] = (
                PersonView(view.known_name, view.reference, view.source_turn)
                if view is not None
                else PersonView(None, "an unfamiliar person", 0)
            )
        self.container.names = names
        self.container.people = people
        self.container.ledgered = initial.people is not None
        return self

    def select_visible(self) -> Self:
        """Require prepared input/names/people; flatten input turn numbers in order.

        Own thought only; speech/action if public OR viewer in audience OR author.
        Narration excluded. Historical ActorId is authoritative, no Player mapping.
        Reject a visible unknown non-Narrator author rather than leak an ID or guess.
        Ignore invisible rows before inspecting their text/identity. Confidential iff
        speech/action and explicit audience and origin whisper, not zone/cluster.
        Copy only VisibleRow fields, no snapshots/audience IDs/transformed metadata.
        """
        initial, names, people = (
            self.container.input,
            self.container.names,
            self.container.people,
        )
        if initial is None or names is None or people is None:
            raise RuntimeError("Character history visibility requires a prepared view")
        visible: list[VisibleRow] = []
        for item in initial.history.inputs:
            for record in item.records:
                kind = record.content_type
                if kind == "narration":
                    continue
                if kind == "thought":
                    if record.speaker != initial.viewer_id:
                        continue
                elif (
                    record.audience is not None
                    and initial.viewer_id not in record.audience
                    and record.speaker != initial.viewer_id
                ):
                    continue
                if record.speaker != "Narrator" and record.speaker not in names:
                    raise ValueError("Invalid character history input")
                visible.append(
                    VisibleRow(
                        item.turn_number,
                        record.speaker,
                        record.content,
                        kind,
                        kind in {"speech", "action"}
                        and record.audience is not None
                        and record.audience_origin == "whisper",
                    )
                )
        self.container.visible = visible
        return self

    def project_identities(self) -> Self:
        initial, names, people, ledgered, rows = (
            self.container.input,
            self.container.names,
            self.container.people,
            self.container.ledgered,
            self.container.visible,
        )
        if initial is None or names is None or people is None or ledgered is None or rows is None:
            raise RuntimeError("History identity projection requires visible rows and view")
        projected: list[ProjectedRow] = []
        for row in rows:
            if row.speaker == "Narrator":
                label = "Narrator"
            elif row.speaker == initial.viewer_id or not ledgered:
                # Ref viewer_speaker_label: no ledger falls back to the canonical name.
                label = names[row.speaker]
            else:
                view = people[row.speaker]
                label = view.known_name or view.reference
            if not ledgered:
                content = projecting.run(
                    TextInput(row.content, names, {}, initial.viewer_id, "unledgered")
                )
                projected.append(
                    ProjectedRow(row.turn_number, label, content, row.kind, row.confidential)
                )
                continue
            # Real child runs; label is authorized first, content still needs prose policy.
            label = projecting.run(TextInput(label, names, people, initial.viewer_id, "label"))
            content = projecting.run(
                TextInput(row.content, names, people, initial.viewer_id, "prose")
            )
            projected.append(
                ProjectedRow(row.turn_number, label, content, row.kind, row.confidential)
            )
        self.container.projected = projected
        return self

    def select_window(self) -> Self:
        r"""Require input/projected rows. None context keeps all; otherwise source policy:

        int(context_max*0.7)-output_tokens; per-row len(content)//4, newest-first
        contiguous suffix, always newest even oversized WHEN budget>0; <=0 keeps
        no suffix. Add last12 speech/action code-anchor POSITIONS using source regex
        r'\b[^\W\da-zà-ÿ]{2,}[-–. ]?\d+\b'; chronological merge, no duplicate positions.
        Pins also apply with <=0 budget, never to thought; None bypasses pin logic.
        Explicit corrections: costs/anchors use projected content, not private IDs or
        unearned names; duplicate equality cannot pull older rows through undo/private
        snapshot comparison. Pin budget is not a strict total prompt token ceiling.
        No llm.estimate reuse: that sums lengths before division, a different heuristic.
        """
        initial, rows = self.container.input, self.container.projected
        if initial is None or rows is None:
            raise RuntimeError("Character history window requires input and projected rows")
        if initial.context_max is None:
            self.container.selected = list(rows)
            return self
        budget = int(initial.context_max * 0.7) - initial.output_tokens
        positions: set[int] = set()
        if budget > 0:
            used = 0
            for position in range(len(rows) - 1, -1, -1):
                cost = len(rows[position].content) // 4
                if positions and used + cost > budget:
                    break
                positions.add(position)
                used += cost
        code_anchor = re.compile(r"\b[^\W\da-zà-ÿ]{2,}[-–. ]?\d+\b")
        pins = [
            position
            for position, row in enumerate(rows)
            if row.kind in {"speech", "action"} and code_anchor.search(row.content) is not None
        ]
        # Positions preserve repeated occurrences without consulting private snapshot equality.
        positions.update(pins[-12:])
        self.container.selected = [
            row for position, row in enumerate(rows) if position in positions
        ]
        return self

    def render(self) -> Self:
        """Require selected rows; render exact source line grammar, newline separated.

        Turn N | TYPE=SPEECH/ACTION/PRIVATE THOUGHT | SPEAKER=label: content.
        Confidential speech/action TYPE is 'WHISPERED <kind> (confidential, not
        everyone present perceived this)'. Preserve whitespace/raw punctuation;
        no generated-output normalization, clipping or content heuristics. Empty '(none)'.
        Set HistoryText; return self. No mutable row/context escapes materialize.
        """
        rows = self.container.selected
        if rows is None:
            raise RuntimeError("Character history rendering requires selected rows")
        lines: list[str] = []
        for row in rows:
            kind = (
                "PRIVATE THOUGHT"
                if row.kind == "thought"
                else "ACTION"
                if row.kind == "action"
                else "SPEECH"
            )
            if row.confidential and row.kind in {"speech", "action"}:
                kind = f"WHISPERED {kind} (confidential, not everyone present perceived this)"
            lines.append(
                f"Turn {row.turn_number} | TYPE={kind} | SPEAKER={row.speaker_label}: {row.content}"
            )
        self.container.text = HistoryText("\n".join(lines) if lines else "(none)")
        return self

    def materialize(self) -> HistoryText:
        if self.container.text is None:
            raise RuntimeError("Character history requires rendered selected rows")
        return self.container.text
