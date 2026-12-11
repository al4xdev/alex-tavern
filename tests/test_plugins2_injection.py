"""One plan, two projections: the booted runtime and the compiled workspace agree.

The runtime side runs the real boot (pointers, cached packages, admission, ordering, plan,
finder, eager import) in a subprocess over a miniature core; the workspace side projects the
same packages with the same planner in this process (file operations only) and runs the
same consumer in another subprocess without any finder.
"""

import json
import os
import subprocess
from pathlib import Path

from test_plugins2_fakes import (
    REPOSITORY,
    FixturePlugin,
    admitted,
    alpha,
    beta,
    fake_core,
    gamma,
    install,
    run_python,
    write_files,
)

from backend_logic.plugins.inject.plan.contracts import Input as PlanInput
from backend_logic.plugins.inject.plan.run import run as plan
from backend_logic.plugins.ordering.contracts import Candidate
from backend_logic.plugins.ordering.contracts import Input as OrderingInput
from backend_logic.plugins.ordering.run import run as order
from backend_logic.plugins.package.contracts import AdmittedPackage
from backend_logic.plugins.project.contracts import Input as ProjectInput
from backend_logic.plugins.project.run import run as project

_OBSERVE = """
    import json
    from backend_logic.demo.consumer import observe
    print(json.dumps(observe(), sort_keys=True))
"""

_BOOT_THEN_OBSERVE = """
    import json
    import sys
    from pathlib import Path

    from backend_logic.plugins.boot.contracts import BootReport, Input
    from backend_logic.plugins.boot.run import run as boot

    core_root = Path(sys.argv[1])
    outcome = boot(Input(data_root=Path(sys.argv[2]), core_root=core_root))
    assert isinstance(outcome, BootReport), outcome
    from backend_logic.demo.consumer import observe

    print(json.dumps(observe(), sort_keys=True))
    print(json.dumps([item.package.manifest.plugin_id for item in outcome.loaded]))
"""


def _planned_workspace(
    core: Path, packages: list[tuple[AdmittedPackage, int]], workspace: Path
) -> Path:
    ordering = order(
        OrderingInput(
            candidates=tuple(
                Candidate(manifest=item.manifest, rank=rank) for item, rank in packages
            ),
            disabled=frozenset(),
        )
    )
    by_id = {item.manifest.plugin_id: item for item, _ in packages}
    injection = plan(
        PlanInput(
            core_root=core,
            packages=tuple(by_id[plugin_id] for plugin_id in ordering.ordered),
            loaded_modules=frozenset(),
        )
    )
    assert not injection.excluded, injection.excluded
    return project(ProjectInput(plan=injection, workspace=workspace)).root


def test_runtime_and_compiled_workspace_observe_the_same_composition(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    plugins = [(alpha(), 0), (beta(), 1), (gamma(), 2)]

    data_root = tmp_path / "data"
    data_root.mkdir()
    for plugin, rank in plugins:
        install(data_root, plugin, order=rank, scratch=tmp_path / "scratch")
    runtime_lines = run_python(
        _BOOT_THEN_OBSERVE, path_root=core, arguments=[str(core), str(data_root)]
    ).splitlines()
    runtime = json.loads(runtime_lines[0])

    packages = [(admitted(plugin, tmp_path / "packages"), rank) for plugin, rank in plugins]
    workspace = _planned_workspace(core, packages, tmp_path / "workspace")
    compiled = json.loads(run_python(_OBSERVE, path_root=workspace))
    untouched = json.loads(run_python(_OBSERVE, path_root=core))

    # Requirements first (alpha < beta), `gamma.before = [beta]` puts gamma inside beta even
    # though Experience order alone would make it outermost; beta's override wins `words`.
    assert json.loads(runtime_lines[1]) == ["fixture.alpha", "fixture.gamma", "fixture.beta"]
    assert runtime == {
        "plain": "beta[gamma[alpha[Howdy, Ana!]]]",
        "loud": "beta[gamma[alpha[HOWDY, ANA?]]]",
        "fetched": ["k", "gamma", "beta"],
        "salutation": "Howdy",
        "greet_module": "backend_logic.demo.greet.run__wrap__beta",
        "fetch_is_async": True,
        "parameters": ["initial:POSITIONAL_OR_KEYWORD", "shout:KEYWORD_ONLY"],
        "plugin_wrap_visible": False,
    }
    assert compiled == runtime
    assert untouched["plain"] == "Hello, Ana!"
    assert untouched["fetched"] == ["k"]

    generated = (workspace / "backend_logic/demo/greet/run.py").read_text(encoding="utf-8")
    assert "run = _wrap__beta(_wrap__gamma(_wrap__alpha(_core_run)))" in generated
    assert (workspace / "backend_logic/demo/greet/run__core.py").is_file()
    assert (workspace / "backend_logic/demo/greet/run__wrap__gamma.py").is_file()
    assert not (workspace / "backend_logic/demo/greet/wrap.py").exists()
    words = (workspace / "backend_logic/demo/greet/words.py").read_text(encoding="utf-8")
    assert "Howdy" in words


_TYPED_GOOD = """
    from typing import Protocol

    from .contracts import Greeting


    class Greet(Protocol):
        def __call__(self, initial: Greeting, *, shout: bool = False) -> str: ...


    def wrap(original_run: Greet) -> Greet:
        def run(initial: Greeting, *, shout: bool = False) -> str:
            return original_run(initial, shout=shout) + "."

        return run
"""

# Internally consistent, but its `F` is not the core run's type: only the projection, where
# the generated `run.py` applies it to the real core run, can reveal that.
_TYPED_WRONG = """
    from typing import Protocol


    class Greet(Protocol):
        def __call__(self, initial: str, *, shout: bool = False) -> str: ...


    def wrap(original_run: Greet) -> Greet:
        def run(initial: str, *, shout: bool = False) -> str:
            return original_run(initial, shout=shout) + "."

        return run
"""


def _mypy(workspace: Path, scratch: Path) -> subprocess.CompletedProcess[str]:
    config = scratch / "mypy.ini"
    config.write_text(
        "[mypy]\nstrict = True\ndisallow_any_explicit = True\n"
        f"cache_dir = {scratch / 'mypy-cache'}\n",
        encoding="utf-8",
    )
    return subprocess.run(
        [
            str(REPOSITORY / ".venv/bin/mypy"),
            "--config-file",
            str(config),
            "-p",
            "backend_logic.demo",
        ],
        cwd=workspace,
        env={**os.environ, "MYPYPATH": str(workspace)},
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


def test_compiled_workspace_lets_mypy_check_wrappers_against_core_types(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    results: dict[str, subprocess.CompletedProcess[str]] = {}
    for label, source in (("good", _TYPED_GOOD), ("wrong", _TYPED_WRONG)):
        plugin = FixturePlugin(
            plugin_id=f"fixture.typed-{label}",
            namespace=f"typed_{label}",
            version="1.0.0",
            injections=[{"target": "backend_logic.demo.greet", "mode": "wrap"}],
            files={"backend_logic/demo/greet/wrap.py": source},
        )
        package = admitted(plugin, tmp_path / label)
        workspace = _planned_workspace(core, [(package, 0)], tmp_path / f"workspace-{label}")
        scratch = tmp_path / f"mypy-{label}"
        scratch.mkdir()
        results[label] = _mypy(workspace, scratch)

    assert results["good"].returncode == 0, results["good"].stdout
    wrong = results["wrong"]
    assert wrong.returncode == 1, wrong.stdout
    # The error is reported where the generated composition applies the wrapper to core run.
    assert "backend_logic/demo/greet/run.py" in wrong.stdout
    assert "arg-type" in wrong.stdout


def test_projection_refuses_a_non_empty_workspace(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    workspace = tmp_path / "workspace"
    write_files(workspace, {"leftover.txt": "x"})
    package = admitted(alpha(), tmp_path / "packages")
    try:
        _planned_workspace(core, [(package, 0)], workspace)
    except FileExistsError:
        return
    raise AssertionError("projection wrote into a non-empty workspace")
