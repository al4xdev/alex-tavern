from typing import Self

from ...contracts import (
    CommandName,
    Descriptor,
    FileInput,
    InputField,
    LocalizedTerms,
    LocalizedText,
    ResultKind,
    TextareaInput,
    TextInput,
)
from ..namespace import IDENTIFIER, namespace_token
from .container import Container
from .contracts import DescriptorError, Input


def _text(value: LocalizedText, label: str) -> LocalizedText:
    admitted = LocalizedText(value.en.strip(), value.pt_br.strip())
    if not admitted.en or not admitted.pt_br:
        raise DescriptorError(f"{label} translations cannot be empty")
    return admitted


def _terms(value: LocalizedTerms, label: str) -> LocalizedTerms:
    admitted: list[tuple[str, ...]] = []
    for locale, terms in (("en", value.en), ("pt-BR", value.pt_br)):
        stripped = tuple(term.strip() for term in terms)
        if not all(stripped):
            raise DescriptorError(f"{label}.{locale} terms cannot be empty")
        if len(stripped) != len(set(stripped)):
            raise DescriptorError(f"{label}.{locale} cannot contain duplicates")
        admitted.append(stripped)
    return LocalizedTerms(admitted[0], admitted[1])


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("descriptor admission requires input")
        return self.container.input

    def admit_name(self) -> Self:
        name = self._input().descriptor.name
        if not IDENTIFIER.fullmatch(name):
            raise DescriptorError("command name must be a lowercase kebab-case identifier")
        self.container.name = CommandName(name)
        return self

    def admit_texts(self) -> Self:
        descriptor = self._input().descriptor
        self.container.title = _text(descriptor.title, "title")
        self.container.summary = _text(descriptor.summary, "summary")
        icon = descriptor.icon
        if not icon.strip() or len(icon) > 32:
            raise DescriptorError("icon must be a non-empty string of at most 32 characters")
        self.container.icon = icon.strip()
        return self

    def admit_aliases(self) -> Self:
        """Aliases are lowercase identifiers; their tokens differ from the name and each other.

        Uniqueness against other commands and the reserved names is the catalog's check.
        """
        name = self.container.name
        if name is None:
            raise RuntimeError("alias admission requires the admitted name")
        aliases = _terms(self._input().descriptor.aliases, "aliases")
        tokens: set[str] = set()
        for locale, terms in (("en", aliases.en), ("pt-BR", aliases.pt_br)):
            for alias in terms:
                token = namespace_token(alias)
                if not IDENTIFIER.fullmatch(token) or alias != alias.lower():
                    raise DescriptorError(
                        f"aliases.{locale} must use lowercase kebab-case identifiers"
                    )
                if token == name or token in tokens:
                    raise DescriptorError("duplicate command name or alias")
                tokens.add(token)
        self.container.aliases = aliases
        return self

    def admit_keywords(self) -> Self:
        self.container.keywords = _terms(self._input().descriptor.keywords, "keywords")
        return self

    def admit_inputs(self) -> Self:
        admitted: list[InputField] = []
        names: set[str] = set()
        for index, item in enumerate(self._input().descriptor.inputs):
            if not IDENTIFIER.fullmatch(item.name):
                raise DescriptorError(f"inputs[{index}].name is invalid")
            if item.name in names:
                raise DescriptorError(f"duplicate input {item.name}")
            names.add(item.name)
            label = _text(item.label, f"inputs[{index}].label")
            hint = _text(item.hint, f"inputs[{index}].hint")
            match item:
                case TextInput():
                    admitted.append(TextInput(item.name, item.required, label, hint))
                case TextareaInput():
                    admitted.append(TextareaInput(item.name, item.required, label, hint))
                case FileInput():
                    if not item.accept or not all(item.accept):
                        raise DescriptorError(
                            f"inputs[{index}].accept must be a non-empty string array"
                        )
                    # bool is an int subclass; a typed `True` still is not a byte limit.
                    if isinstance(item.max_bytes, bool) or item.max_bytes <= 0:
                        raise DescriptorError(
                            f"inputs[{index}].max_bytes must be a positive integer"
                        )
                    admitted.append(
                        FileInput(
                            item.name, item.required, label, hint, item.accept, item.max_bytes
                        )
                    )
        self.container.inputs = tuple(admitted)
        return self

    def admit_result_kind(self) -> Self:
        initial = self._input()
        result_kind = initial.descriptor.result_kind
        if "/" not in result_kind or result_kind.endswith("/"):
            raise DescriptorError("result_kind must be a namespaced identifier")
        if not (result_kind.startswith("core/") or result_kind.startswith(f"{initial.plugin_id}/")):
            raise DescriptorError(f"result_kind must use core/ or {initial.plugin_id}/ namespace")
        self.container.result_kind = ResultKind(result_kind)
        return self

    def materialize(self) -> Descriptor:
        container = self.container
        if (
            container.name is None
            or container.title is None
            or container.summary is None
            or container.icon is None
            or container.aliases is None
            or container.keywords is None
            or container.inputs is None
            or container.result_kind is None
        ):
            raise RuntimeError("descriptor admission is incomplete")
        return Descriptor(
            container.name,
            container.title,
            container.summary,
            container.icon,
            container.aliases,
            container.keywords,
            container.inputs,
            container.result_kind,
        )
