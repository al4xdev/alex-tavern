"""Builders shared by the Plugins 2 tests: fixture plugin packages and a miniature core.

No tests live here. The miniature core is a real core tree on disk (`backend_logic/` with the
plugin platform and storage mechanisms copied from this repository, plus a tiny `demo`
domain), so a subprocess can boot plugins into it exactly as the application boots into the
real core. The pytest process itself never installs a finder or imports a target.
"""

import json
import os
import shutil
import subprocess
import sys
import textwrap
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import AdmittedPackage
from backend_logic.plugins.package.pack.run import run as pack
from backend_logic.storage.files import JsonValue

REPOSITORY = Path(__file__).resolve().parents[1]

# The platform modules a booting process imports; everything else in the fake core is demo.
_PLATFORM = (
    "backend_logic/plugins/package",
    "backend_logic/plugins/ordering",
    "backend_logic/plugins/inject",
    "backend_logic/plugins/project",
    "backend_logic/plugins/boot",
    "backend_logic/plugins/space",
    "backend_logic/plugins/journal",
    "backend_logic/storage",
)
_PLATFORM_FILES = (
    "backend_logic/__init__.py",
    "backend_logic/plugins/__init__.py",
    "backend_logic/plugins/contracts.py",
    "backend_logic/extensions/__init__.py",
    "backend_frontend/__init__.py",
)

DEMO_FILES: Mapping[str, str] = {
    "backend_logic/demo/__init__.py": '"""A miniature domain for injection tests."""\n',
    "backend_logic/demo/greet/__init__.py": "",
    "backend_logic/demo/greet/contracts.py": """
        from dataclasses import dataclass


        @dataclass(frozen=True)
        class Greeting:
            name: str
            punctuation: str
    """,
    "backend_logic/demo/greet/words.py": """
        def salutation() -> str:
            return "Hello"
    """,
    "backend_logic/demo/greet/run.py": """
        from .contracts import Greeting
        from .words import salutation


        def run(initial: Greeting, *, shout: bool = False) -> str:
            text = f"{salutation()}, {initial.name}{initial.punctuation}"
            return text.upper() if shout else text
    """,
    "backend_logic/demo/fetch/__init__.py": "",
    "backend_logic/demo/fetch/run.py": """
        import asyncio


        async def run(key: str) -> list[str]:
            await asyncio.sleep(0)
            return [key]
    """,
    "backend_logic/demo/consumer.py": """
        import asyncio
        import importlib.util
        import inspect

        from backend_logic.demo.fetch.run import run as fetch
        from backend_logic.demo.greet.contracts import Greeting
        from backend_logic.demo.greet.run import run as greet
        from backend_logic.demo.greet.words import salutation


        def observe() -> dict[str, str | bool | list[str]]:
            plain = greet(Greeting("Ana", "!"))
            loud = greet(Greeting("Ana", "?"), shout=True)
            fetched = asyncio.run(fetch("k"))
            parameters = [
                f"{parameter.name}:{parameter.kind.name}"
                for parameter in inspect.signature(greet, follow_wrapped=False).parameters.values()
            ]
            return {
                "plain": plain,
                "loud": loud,
                "fetched": fetched,
                "salutation": salutation(),
                "greet_module": greet.__module__,
                "fetch_is_async": inspect.iscoroutinefunction(fetch),
                "parameters": parameters,
                "plugin_wrap_visible": (
                    importlib.util.find_spec("backend_logic.demo.greet.wrap") is not None
                ),
            }
    """,
}


def write_files(root: Path, files: Mapping[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")


def fake_core(root: Path, extra: Mapping[str, str] | None = None) -> Path:
    """A core root with the real platform and the demo domain; returns `root`."""
    for relative in _PLATFORM:
        shutil.copytree(
            REPOSITORY / relative,
            root / relative,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    for relative in _PLATFORM_FILES:
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPOSITORY / relative, root / relative)
    write_files(root, DEMO_FILES)
    if extra:
        write_files(root, extra)
    return root


@dataclass(frozen=True)
class FixturePlugin:
    plugin_id: str
    namespace: str
    version: str
    injections: Sequence[Mapping[str, str]]
    files: Mapping[str, str]
    requires: Sequence[Mapping[str, str]] = ()
    order: Mapping[str, Sequence[str]] | None = None
    settings: Sequence[Mapping[str, JsonValue]] = ()

    def manifest(self) -> dict[str, JsonValue]:
        document: dict[str, JsonValue] = {
            "schema_version": 2,
            "id": self.plugin_id,
            "namespace": self.namespace,
            "name": self.plugin_id,
            "description": "",
            "license": "MIT",
            "version": self.version,
            "authors": ["Tests"],
            "requires": [dict(item) for item in self.requires],
            "permissions": [],
            "injections": [dict(item) for item in self.injections],
        }
        if self.order is not None:
            document["order"] = {key: list(value) for key, value in self.order.items()}
        if self.settings:
            document["settings"] = [dict(item) for item in self.settings]
        return document

    def write(self, root: Path) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        (root / "plugin.json").write_text(json.dumps(self.manifest(), indent=2), encoding="utf-8")
        write_files(root, self.files)
        return root


_GREET_PROTOCOL = """
    from typing import Protocol

    from .contracts import Greeting


    class Greet(Protocol):
        def __call__(self, initial: Greeting, *, shout: bool = False) -> str: ...
"""

_FETCH_PROTOCOL = """
    from collections.abc import Awaitable
    from typing import Protocol


    class Fetch(Protocol):
        def __call__(self, key: str) -> Awaitable[list[str]]: ...
"""


def alpha() -> FixturePlugin:
    """Adds a shared extension package and wraps greet with it (abort)."""
    return FixturePlugin(
        plugin_id="fixture.alpha",
        namespace="alpha",
        version="1.2.0",
        injections=[
            {"target": "backend_logic.extensions.alpha", "mode": "add"},
            {"target": "backend_logic.demo.greet", "mode": "wrap"},
        ],
        files={
            "backend_logic/extensions/alpha/__init__.py": """
                def tag(label: str, text: str) -> str:
                    return f"{label}[{text}]"
            """,
            "backend_logic/demo/greet/wrap.py": _GREET_PROTOCOL
            + """

    from backend_logic.extensions.alpha import tag


    def wrap(original_run: Greet) -> Greet:
        def run(initial: Greeting, *, shout: bool = False) -> str:
            return tag("alpha", original_run(initial, shout=shout))

        return run
""",
        },
    )


def beta() -> FixturePlugin:
    """Requires alpha; overrides `words.py`, wraps greet (sync) and fetch (async)."""
    return FixturePlugin(
        plugin_id="fixture.beta",
        namespace="beta",
        version="0.3.1",
        requires=[{"id": "fixture.alpha", "version": "^1.0.0"}],
        injections=[
            {"target": "backend_logic.demo.greet", "mode": "override"},
            {"target": "backend_logic.demo.greet", "mode": "wrap"},
            {"target": "backend_logic.demo.fetch", "mode": "wrap"},
        ],
        files={
            "backend_logic/demo/greet/words.py": """
                def salutation() -> str:
                    return "Howdy"
            """,
            "backend_logic/demo/greet/wrap.py": _GREET_PROTOCOL
            + """

    from backend_logic.extensions.alpha import tag


    def wrap(original_run: Greet) -> Greet:
        def run(initial: Greeting, *, shout: bool = False) -> str:
            return tag("beta", original_run(initial, shout=shout))

        return run
""",
            "backend_logic/demo/fetch/wrap.py": _FETCH_PROTOCOL
            + """

    def wrap(original_run: Fetch) -> Fetch:
        async def run(key: str) -> list[str]:
            return [*await original_run(key), "beta"]

        return run
""",
        },
    )


def gamma() -> FixturePlugin:
    """No requirements; `order.before` beta puts it inside beta. Fallback wrappers."""
    return FixturePlugin(
        plugin_id="fixture.gamma",
        namespace="gamma",
        version="2.0.0",
        order={"before": ["fixture.beta"], "after": []},
        injections=[
            {"target": "backend_logic.demo.greet", "mode": "wrap", "on_error": "fallback"},
            {"target": "backend_logic.demo.fetch", "mode": "wrap", "on_error": "fallback"},
        ],
        files={
            "backend_logic/demo/greet/wrap.py": _GREET_PROTOCOL
            + """

    def wrap(original_run: Greet) -> Greet:
        def run(initial: Greeting, *, shout: bool = False) -> str:
            return "gamma[" + original_run(initial, shout=shout) + "]"

        return run
""",
            "backend_logic/demo/fetch/wrap.py": _FETCH_PROTOCOL
            + """

    def wrap(original_run: Fetch) -> Fetch:
        async def run(key: str) -> list[str]:
            return [*await original_run(key), "gamma"]

        return run
""",
        },
    )


def admitted(plugin: FixturePlugin, directory: Path) -> AdmittedPackage:
    return admit(plugin.write(directory / plugin.plugin_id))


def install(data_root: Path, plugin: FixturePlugin, *, order: int, scratch: Path) -> None:
    """Write the cached package and its activation pointer, as activation would."""
    source = plugin.write(scratch / f"source-{plugin.plugin_id}")
    sha256 = pack(admit(source)).sha256
    cached = data_root / "plugins" / "cached" / plugin.plugin_id / plugin.version / sha256
    shutil.copytree(source, cached)
    started = data_root / "plugins" / "started"
    started.mkdir(parents=True, exist_ok=True)
    pointer: dict[str, JsonValue] = {
        "plugin_id": plugin.plugin_id,
        "version": plugin.version,
        "sha256": sha256,
        "order": order,
    }
    (started / f"{plugin.plugin_id}.json").write_text(json.dumps(pointer), encoding="utf-8")


def run_python(script: str, *, path_root: Path, arguments: Sequence[str] = ()) -> str:
    """Run `script` in a fresh interpreter whose only project import root is `path_root`."""
    environment = {
        **os.environ,
        "PYTHONPATH": str(path_root),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    result = subprocess.run(
        [sys.executable, "-B", "-c", textwrap.dedent(script), *arguments],
        cwd=path_root,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if result.returncode != 0:
        raise AssertionError(f"subprocess failed ({result.returncode}):\n{result.stderr}")
    return result.stdout
