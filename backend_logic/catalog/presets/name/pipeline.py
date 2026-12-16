import re
from typing import Self

from ..contracts import PresetName
from ..errors import PresetValidationError
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: str) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def strip_whitespace(self) -> Self:
        """Require input; set normalized by surrounding-whitespace removal; no I/O."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Preset name normalization requires input.")
        self.container.normalized = initial.strip()
        return self

    def validate_grammar(self, *, pattern: str, max_length: int) -> Self:
        """Require normalized; set name only after full grammar/length admission.

        Reject invalid/empty names with invalid_preset_name; do not rewrite case,
        internal punctuation or characters beyond the explicit whitespace step.
        """
        normalized = self.container.normalized
        if normalized is None:
            raise RuntimeError("Preset name admission requires normalized input.")
        if len(normalized) > max_length or re.fullmatch(pattern, normalized) is None:
            raise PresetValidationError(
                "invalid_preset_name",
                f"Preset name must use 1-{max_length} lowercase letters, numbers, "
                "or single hyphens.",
            )
        self.container.name = PresetName(normalized)
        return self

    def materialize(self) -> PresetName:
        """Require admitted name; constructing the nominal str alone is not validation."""
        name = self.container.name
        if name is None:
            raise RuntimeError("Preset name output requires an admitted name.")
        return name
