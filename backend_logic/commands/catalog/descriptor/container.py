from dataclasses import dataclass

from ...contracts import CommandName, InputField, LocalizedTerms, LocalizedText, ResultKind
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    name: CommandName | None = None
    title: LocalizedText | None = None
    summary: LocalizedText | None = None
    icon: str | None = None
    aliases: LocalizedTerms | None = None
    keywords: LocalizedTerms | None = None
    inputs: tuple[InputField, ...] | None = None
    result_kind: ResultKind | None = None
