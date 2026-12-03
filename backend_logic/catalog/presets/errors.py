"""Typed existing preset error codes; transport status formatting is not domain logic."""

from typing import Literal

type ValidationCode = Literal[
    "invalid_preset_name",
    "invalid_preset",
    "invalid_character",
    "invalid_avatar",
    "avatar_too_large",
]
type ConflictCode = Literal[
    "builtin_character", "replace_confirmation_required", "revision_conflict", "preset_missing"
]


class PresetValidationError(ValueError):
    def __init__(self, code: ValidationCode, message: str) -> None:
        self.code = code
        super().__init__(message)


class PresetConflictError(ValueError):
    def __init__(self, code: ConflictCode, message: str) -> None:
        self.code = code
        super().__init__(message)
