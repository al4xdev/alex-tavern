"""SemVer 2.0 values and the small constraint language of `requires`.

Semantics follow the original manifest contract: build metadata never affects precedence,
a bare version means `=`, `^` keeps the major version and `~` keeps major and minor
(no npm-style special case for 0.x). An empty constraint is rejected; `*` accepts any version.
"""

import re
from dataclasses import dataclass
from typing import Literal, Self

_VERSION = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)

type ConstraintOperator = Literal[">=", "<=", ">", "<", "^", "~", "="]


class VersionError(ValueError):
    pass


def _compare_identifiers(left: str, right: str) -> int:
    left_numeric = left.isdigit()
    right_numeric = right.isdigit()
    if left_numeric and right_numeric:
        return (int(left) > int(right)) - (int(left) < int(right))
    if left_numeric != right_numeric:
        return -1 if left_numeric else 1
    return (left > right) - (left < right)


@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...]
    build: tuple[str, ...]

    @classmethod
    def parse(cls, text: str) -> Self:
        match = _VERSION.fullmatch(text)
        if match is None:
            raise VersionError(f"not a strict SemVer 2.0 version: {text!r}")
        major: str = match.group(1)
        minor: str = match.group(2)
        patch: str = match.group(3)
        prerelease_text: str | None = match.group(4)
        build_text: str | None = match.group(5)
        prerelease = tuple(prerelease_text.split(".")) if prerelease_text else ()
        build = tuple(build_text.split(".")) if build_text else ()
        if any(part.isdigit() and len(part) > 1 and part.startswith("0") for part in prerelease):
            raise VersionError(
                f"numeric prerelease identifiers cannot have leading zeros: {text!r}"
            )
        return cls(int(major), int(minor), int(patch), prerelease, build)

    def __str__(self) -> str:
        text = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            text += "-" + ".".join(self.prerelease)
        if self.build:
            text += "+" + ".".join(self.build)
        return text

    def compare(self, other: SemVer) -> int:
        """Precedence: -1, 0 or 1. Build metadata is ignored."""
        core = (self.major, self.minor, self.patch)
        other_core = (other.major, other.minor, other.patch)
        if core != other_core:
            return -1 if core < other_core else 1
        if not self.prerelease or not other.prerelease:
            # A release outranks any prerelease of the same core version.
            return (not self.prerelease) - (not other.prerelease)
        for left, right in zip(self.prerelease, other.prerelease, strict=False):
            order = _compare_identifiers(left, right)
            if order:
                return order
        return (len(self.prerelease) > len(other.prerelease)) - (
            len(self.prerelease) < len(other.prerelease)
        )


@dataclass(frozen=True)
class ConstraintClause:
    operator: ConstraintOperator
    version: SemVer

    def accepts(self, actual: SemVer) -> bool:
        order = actual.compare(self.version)
        match self.operator:
            case ">=":
                return order >= 0
            case "<=":
                return order <= 0
            case ">":
                return order > 0
            case "<":
                return order < 0
            case "=":
                return order == 0
            case "^":
                return order >= 0 and actual.major == self.version.major
            case "~":
                return order >= 0 and (actual.major, actual.minor) == (
                    self.version.major,
                    self.version.minor,
                )


# Longest operators first so ">=" is never read as ">" followed by "=1.0.0".
_OPERATORS: tuple[ConstraintOperator, ...] = (">=", "<=", ">", "<", "^", "~", "=")


@dataclass(frozen=True)
class VersionConstraint:
    """`*` (no clauses) or comma-joined clauses that must all accept the version."""

    text: str
    clauses: tuple[ConstraintClause, ...]

    @classmethod
    def parse(cls, text: str) -> Self:
        stripped = text.strip()
        if not stripped:
            raise VersionError("version constraint cannot be empty; use '*' for any version")
        if stripped == "*":
            return cls(text=stripped, clauses=())
        clauses: list[ConstraintClause] = []
        for raw_clause in stripped.split(","):
            clause = raw_clause.strip()
            if not clause:
                raise VersionError(f"empty clause in version constraint {text!r}")
            operator: ConstraintOperator = "="
            for candidate in _OPERATORS:
                if clause.startswith(candidate):
                    operator = candidate
                    clause = clause.removeprefix(candidate).strip()
                    break
            clauses.append(ConstraintClause(operator, SemVer.parse(clause)))
        return cls(text=stripped, clauses=tuple(clauses))

    def satisfied_by(self, version: SemVer) -> bool:
        return all(clause.accepts(version) for clause in self.clauses)
