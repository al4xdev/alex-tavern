from dataclasses import dataclass

from ...contracts import InputField
from ..contracts import Submission


@dataclass(frozen=True)
class Input:
    """`inputs` come from an admitted descriptor (unique, valid names)."""

    inputs: tuple[InputField, ...]
    submission: Submission
