"""Command catalog admission: the registry seam, descriptor rules and the shared namespace.

The registry seam is replaced the way a plugin wrap replaces it (module attribute), so the
real `catalog.run` collects and admits exactly what a wrapped registry would return.
"""

from collections.abc import Callable
from dataclasses import replace

import pytest

from backend_logic.commands.catalog import run as cataloging
from backend_logic.commands.catalog.contracts import Rejection
from backend_logic.commands.contracts import (
    Command,
    CommandContext,
    CommandName,
    CommandRequest,
    Descriptor,
    FileInput,
    LocalizedTerms,
    LocalizedText,
    ResultKind,
    TextareaInput,
    TextInput,
)
from backend_logic.commands.registry import run as registering
from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue


async def _echo(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
    return {"values": dict(request.values), "turn": context.turn_number}


def text(en: str, pt: str | None = None) -> LocalizedText:
    return LocalizedText(en, pt if pt is not None else en)


def descriptor(
    name: str,
    *,
    aliases: LocalizedTerms | None = None,
    result_kind: str = "core/character-preset-draft",
) -> Descriptor:
    return Descriptor(
        CommandName(name),
        text("Convert", "Converter"),
        text("Turn a card into a preset.", "Transforma um card em preset."),
        "wand",
        aliases if aliases is not None else LocalizedTerms((), ()),
        LocalizedTerms(("card",), ("cartao",)),
        (
            TextareaInput("source", False, text("Source", "Fonte"), text("Paste it.", "Cole.")),
            FileInput(
                "card", False, text("Card"), text("PNG or JSON."), ("image/png", ".json"), 4096
            ),
        ),
        ResultKind(result_kind),
    )


def command(plugin_id: str, item: Descriptor) -> Command:
    return Command(PluginId(plugin_id), f"{plugin_id} name", "1.0.0", item, _echo)


def install(monkeypatch: pytest.MonkeyPatch, *commands: Command) -> None:
    def registry() -> tuple[Command, ...]:
        return commands

    monkeypatch.setattr(registering, "run", registry)


def test_core_contributes_no_command() -> None:
    catalog = cataloging.run()
    assert catalog.commands == () and catalog.rejected == ()


def test_admitted_descriptors_are_normalized_and_sorted(monkeypatch: pytest.MonkeyPatch) -> None:
    spaced = replace(
        descriptor("zeta", aliases=LocalizedTerms(("  zed ",), ("zê",))),
        title=text("  Zeta  ", " Zeta pt "),
        icon=" star ",
        inputs=(TextInput("name", True, text(" Name "), text("Hint")),),
    )
    install(
        monkeypatch, command("dev.example.a", spaced), command("dev.example.a", descriptor("alpha"))
    )

    catalog = cataloging.run()

    assert [item.descriptor.name for item in catalog.commands] == ["alpha", "zeta"]
    zeta = catalog.commands[1].descriptor
    assert zeta.title == LocalizedText("Zeta", "Zeta pt")
    assert zeta.icon == "star"
    # Stored stripped; the accent-free token (`ze`) is what occupies the namespace.
    assert zeta.aliases == LocalizedTerms(("zed",), ("zê",))
    assert zeta.inputs == (TextInput("name", True, text("Name"), text("Hint")),)
    assert catalog.find("zeta") is catalog.commands[1]
    assert catalog.find("zed") is None  # aliases do not resolve executions
    assert catalog.rejected == ()


def _input(item: TextInput | FileInput) -> Callable[[Descriptor], Descriptor]:
    def change(base: Descriptor) -> Descriptor:
        return replace(base, inputs=(item, item) if isinstance(item, TextInput) else (item,))

    return change


_BROKEN: list[tuple[Callable[[Descriptor], Descriptor], str]] = [
    (lambda item: replace(item, name=CommandName("Bad_Name")), "lowercase kebab-case"),
    (lambda item: replace(item, title=text("ok", "  ")), "title translations cannot be empty"),
    (lambda item: replace(item, icon="x" * 33), "icon must be"),
    (lambda item: replace(item, aliases=LocalizedTerms(("Upper",), ())), "aliases.en must use"),
    (
        lambda item: replace(item, aliases=LocalizedTerms(("convert",), ())),
        "duplicate command name or alias",
    ),
    (
        lambda item: replace(item, aliases=LocalizedTerms(("conv",), ("c\u00f4nv",))),
        "duplicate command name or alias",
    ),
    (
        lambda item: replace(item, keywords=LocalizedTerms(("a", " a"), ())),
        "keywords.en cannot contain duplicates",
    ),
    (lambda item: replace(item, result_kind=ResultKind("plain")), "namespaced identifier"),
    (
        lambda item: replace(item, result_kind=ResultKind("dev.other/x")),
        "must use core/ or dev.example.a/",
    ),
    (_input(TextInput("x", False, text("X"), text("X"))), "duplicate input x"),
    (
        _input(FileInput("f", False, text("F"), text("F"), (), 10)),
        "accept must be a non-empty",
    ),
    (
        _input(FileInput("f", False, text("F"), text("F"), ("a",), 0)),
        "max_bytes must be a positive integer",
    ),
    (
        _input(FileInput("f", False, text("F"), text("F"), ("a",), True)),
        "max_bytes must be a positive integer",
    ),
]


@pytest.mark.parametrize(("change", "message"), _BROKEN)
def test_a_rule_violation_rejects_every_command_of_its_plugin(
    monkeypatch: pytest.MonkeyPatch, change: Callable[[Descriptor], Descriptor], message: str
) -> None:
    install(
        monkeypatch,
        command("dev.example.a", descriptor("fine")),
        command("dev.example.a", change(descriptor("convert"))),
        command("dev.example.b", descriptor("other", result_kind="dev.example.b/x")),
    )

    catalog = cataloging.run()

    assert [item.descriptor.name for item in catalog.commands] == ["other"]
    assert len(catalog.rejected) == 1
    assert catalog.rejected[0].plugin_id == "dev.example.a"
    assert message in catalog.rejected[0].message


def test_reserved_names_and_earlier_owners_win(monkeypatch: pytest.MonkeyPatch) -> None:
    install(
        monkeypatch,
        command("dev.example.a", descriptor("convert", aliases=LocalizedTerms(("cv",), ()))),
        # Its pt-BR alias folds to `cv`, already owned by the earlier plugin.
        command("dev.example.b", descriptor("export", aliases=LocalizedTerms((), ("cv",)))),
        command("dev.example.c", descriptor("ajuda")),
        command("dev.example.d", descriptor("x", aliases=LocalizedTerms(("undo",), ()))),
    )

    catalog = cataloging.run()

    assert [item.plugin_id for item in catalog.commands] == ["dev.example.a"]
    assert catalog.rejected == (
        Rejection(
            PluginId("dev.example.b"),
            "command name or alias /cv is already reserved by dev.example.a",
        ),
        Rejection(
            PluginId("dev.example.c"),
            "command name or alias /ajuda is already reserved by Alex Tavern",
        ),
        Rejection(
            PluginId("dev.example.d"),
            "command name or alias /undo is already reserved by Alex Tavern",
        ),
    )


def test_one_plugin_cannot_register_a_name_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    install(
        monkeypatch,
        command("dev.example.a", descriptor("convert")),
        command("dev.example.a", descriptor("convert")),
    )

    catalog = cataloging.run()

    assert catalog.commands == ()
    assert catalog.rejected[0].message.endswith("already reserved by dev.example.a")
