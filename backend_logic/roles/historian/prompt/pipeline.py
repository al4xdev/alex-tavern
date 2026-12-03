from typing import Self

from backend_logic.roles.historian.select.run import run as select_public

from .container import Container
from .contracts import Input, Prompt


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_public(self) -> Self:
        """Require empty/input; keep only events everyone present perceived, no thoughts."""
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Historian selection requires empty stage and input")
        self.container.public = select_public(initial.events)
        self.container.stage = "selected"
        return self

    def render_user(self) -> Self:
        """Require selection; store the summary and event lines, labelled by public name."""
        initial = self.container.input
        public = self.container.public
        if self.container.stage != "selected" or initial is None or public is None:
            raise RuntimeError("Historian user rendering requires selected events")
        lines = [
            "CURRENT STORY SUMMARY:",
            f"  {initial.story_summary or '(none yet)'}",
            "",
            "EVENTS TO SUMMARIZE (oldest to newest, being discarded after this):",
        ]
        for event in public:
            label = (
                "Narrator"
                if event.speaker == "Narrator"
                else initial.references.public(event.speaker)
            )
            lines.append(
                f"  Turn {event.turn_number} | TYPE={event.content_type}"
                f" | SPEAKER={label}: {event.content}"
            )
        lines.append("")
        self.container.user = "\n".join(lines)
        self.container.stage = "user"
        return self

    def render_system(self) -> Self:
        """Require user text; store the Historian rules plus the stripped directives block."""
        initial = self.container.input
        if self.container.stage != "user" or initial is None:
            raise RuntimeError("Historian system rendering requires user text")
        prompt = (
            "You are a Historian distilling the story so far, so it keeps fitting a\n"
            "smaller model's limited context window. You receive only public, observable\n"
            "events. Fold anything that still matters into the running world summary.\n"
            "\n"
            "FIELDS:\n"
            '- "story_summary": the FULL rewritten world summary; merge the current\n'
            "  summary with anything new from these events that matters going forward:\n"
            "  key facts, open promises or threats, relationships that changed, items\n"
            "  or people that appeared or disappeared. Prioritize not losing\n"
            "  information over brevity, but stay dense, not verbose.\n"
            "RULES:\n"
            "- These events are being discarded after this. If something matters\n"
            "  later in the public world, it must survive into story_summary.\n"
            "- TYPE=speech is an attributed claim, not automatically a canonical world fact.\n"
            "- TYPE=action is an attempt until a later TYPE=narration confirms its outcome.\n"
            "- Preserve uncertainty, unknown identities, unresolved threads, and attribution.\n"
            "  Never turn an unsupported claim or inference into an unqualified fact.\n"
            "- Never include private thoughts or inferred private mental state.\n"
        )
        directives = initial.narrator_directives.strip()
        if directives:
            prompt += (
                f"\nWORLD DIRECTIVES (tone, rules, setting; always respect these):\n{directives}\n"
            )
        self.container.system = prompt
        self.container.stage = "system"
        return self

    def materialize(self) -> Prompt:
        if (
            self.container.stage != "system"
            or self.container.system is None
            or self.container.user is None
            or self.container.public is None
        ):
            raise RuntimeError("Historian prompt has not completed")
        return Prompt(self.container.system, self.container.user, len(self.container.public))
