"""Builders shared by the plugin CLI tests; no tests live here.

The CLI always runs in a subprocess (`tools/plugins/cli.py`, the repository interpreter) and
plans against the real core tree of this repository. Fixture plugins wrap real seams from
docs/design/plugin-seams.md: `sessions.turn.input.transform` (async, `InputTexts`) and
`roles.director.beat.context` (sync).
"""

import subprocess
import sys
from pathlib import Path

from test_plugins2_fakes import REPOSITORY, FixturePlugin

CLI = REPOSITORY / "tools" / "plugins" / "cli.py"
RUFF = REPOSITORY / ".venv" / "bin" / "ruff"

TRANSFORM = "backend_logic.sessions.turn.input.transform"
CONTEXT = "backend_logic.roles.director.beat.context"


def cli(*arguments: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CLI), *map(str, arguments)],
        cwd=REPOSITORY,
        capture_output=True,
        text=True,
        check=False,
        timeout=900,
    )


def tagging_transform(label: str) -> str:
    """An async transform wrapper that tags, with base's helper, the speech it gets back."""
    return f"""
from dataclasses import replace
from typing import Protocol

from backend_logic.extensions.base import tag

from ..contracts import InputTexts


class Run(Protocol):
    async def __call__(self, initial: InputTexts) -> InputTexts: ...


def wrap(original_run: Run) -> Run:
    async def run(initial: InputTexts) -> InputTexts:
        result = await original_run(initial)
        return replace(result, speech=tag({label!r}, result.speech))

    return run
"""


def speech_test(expected: str) -> str:
    """A plugin test that calls the composed transform run of its workspace."""
    return f"""
import asyncio

from backend_logic.sessions.turn.input.contracts import InputTexts
from backend_logic.sessions.turn.input.transform import run as transform


def test_the_composed_transform_tags_speech_in_plan_order() -> None:
    texts = InputTexts(speech="hi", thought="", action="", event="")
    assert asyncio.run(transform.run(texts)).speech == {expected!r}
"""


def base_plugin(version: str = "1.0.0") -> FixturePlugin:
    """Adds a shared helper package and wraps the transform with it."""
    return FixturePlugin(
        plugin_id="dev.cli-test.base",
        namespace="base",
        version=version,
        injections=[
            {"target": "backend_logic.extensions.base", "mode": "add"},
            {"target": TRANSFORM, "mode": "wrap"},
        ],
        files={
            "backend_logic/extensions/base/__init__.py": """
                def tag(label: str, text: str) -> str:
                    return f"{label}[{text}]"
            """,
            "backend_logic/sessions/turn/input/transform/wrap.py": tagging_transform("base"),
            "tests/test_base.py": speech_test("base[hi]"),
        },
    )


def main_plugin(constraint: str = "^1.0.0") -> FixturePlugin:
    """Requires base and imports its helper; its own wrapper is outer in plan order."""
    return FixturePlugin(
        plugin_id="dev.cli-test.main",
        namespace="main",
        version="0.1.0",
        requires=[{"id": "dev.cli-test.base", "version": constraint}],
        injections=[{"target": TRANSFORM, "mode": "wrap"}],
        files={
            "backend_logic/sessions/turn/input/transform/wrap.py": tagging_transform("main"),
            "tests/test_main.py": speech_test("main[base[hi]]"),
        },
    )


# Internally consistent, but `str` is not the context seam's `Input`: only the generated
# composition, which applies `wrap` to the real core run, can reveal that.
WRONG_CONTEXT_WRAP = """
from typing import Protocol


class Run(Protocol):
    def __call__(self, initial: str) -> tuple[str, ...]: ...


def wrap(original_run: Run) -> Run:
    def run(initial: str) -> tuple[str, ...]:
        return original_run(initial)

    return run
"""


def wrong_plugin() -> FixturePlugin:
    return FixturePlugin(
        plugin_id="dev.cli-test.wrong",
        namespace="wrong",
        version="0.1.0",
        injections=[{"target": CONTEXT, "mode": "wrap"}],
        files={"backend_logic/roles/director/beat/context/wrap.py": WRONG_CONTEXT_WRAP},
    )
