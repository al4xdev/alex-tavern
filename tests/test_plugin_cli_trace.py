"""`trace` shows the plan the runtime would install: order, layers, shadows and exclusions."""

from pathlib import Path

from test_plugin_cli_fakes import CONTEXT, TRANSFORM, cli
from test_plugins2_fakes import FixturePlugin

_WRAP = """
from typing import Protocol

from ..contracts import InputTexts


class Run(Protocol):
    async def __call__(self, initial: InputTexts) -> InputTexts: ...


def wrap(original_run: Run) -> Run:
    return original_run
"""

_CONTRACTS_OVERRIDE = '"""An override is only planned here, never imported."""\n'


def _plugin(
    name: str,
    *,
    requires: tuple[str, ...] = (),
    before: tuple[str, ...] = (),
    override: bool = False,
    on_error: str = "abort",
    wrap: bool = True,
) -> FixturePlugin:
    injections: list[dict[str, str]] = []
    files = {}
    if override:
        injections.append({"target": CONTEXT, "mode": "override"})
        files["backend_logic/roles/director/beat/context/contracts.py"] = _CONTRACTS_OVERRIDE
    if wrap:
        injections.append({"target": TRANSFORM, "mode": "wrap", "on_error": on_error})
        files["backend_logic/sessions/turn/input/transform/wrap.py"] = _WRAP
    return FixturePlugin(
        plugin_id=f"dev.trace.{name}",
        namespace=name,
        version="1.0.0",
        requires=[{"id": f"dev.trace.{item}", "version": "^1.0.0"} for item in requires],
        order={"before": [f"dev.trace.{item}" for item in before], "after": []},
        injections=injections,
        files=files,
    )


def _body(stdout: str) -> list[str]:
    return stdout.splitlines()[1:]


def test_trace_lists_plan_order_and_each_target_layer_in_order(tmp_path: Path) -> None:
    root = tmp_path / "plugins"
    _plugin("alpha", override=True).write(root / "alpha")
    _plugin("beta", requires=("alpha",), override=True).write(root / "beta")
    # Without the hint id order would put gamma after beta; `before` makes it inner to beta.
    _plugin("gamma", before=("beta",), on_error="fallback").write(root / "gamma")
    top = _plugin("top", requires=("beta", "gamma")).write(root / "top")

    traced = cli("trace", top, "--plugins-root", root)
    assert traced.returncode == 0, traced.stdout
    assert traced.stdout.splitlines()[0] == f"plugin dev.trace.top 1.0.0 [top] at {top}"
    assert _body(traced.stdout) == [
        "plan order (requirements first; wrappers compose inner to outer):",
        "  1. dev.trace.alpha 1.0.0 [alpha]",
        "  2. dev.trace.gamma 1.0.0 [gamma]",
        "  3. dev.trace.beta 1.0.0 [beta]",
        "  4. dev.trace.top 1.0.0 [top]",
        "targets:",
        f"  {CONTEXT}",
        "    override contracts.py: dev.trace.beta (shadows dev.trace.alpha)",
        f"  {TRANSFORM}",
        "    wrap run (inner to outer):",
        "      1. dev.trace.alpha  run__wrap__alpha  on_error=abort",
        "      2. dev.trace.gamma  run__wrap__gamma  on_error=fallback",
        "      3. dev.trace.beta  run__wrap__beta  on_error=abort",
        "      4. dev.trace.top  run__wrap__top  on_error=abort",
        "exclusions and conflicts: none",
    ]


def test_trace_reports_conflicts_and_their_cascade(tmp_path: Path) -> None:
    root = tmp_path / "plugins"
    _plugin("left", override=True, wrap=False).write(root / "left")
    _plugin("right", override=True, wrap=False).write(root / "right")
    pair = _plugin("pair", requires=("left", "right")).write(root / "pair")

    traced = cli("trace", pair, "--plugins-root", root)
    assert traced.returncode == 0, traced.stdout
    assert _body(traced.stdout) == [
        "plan order (requirements first; wrappers compose inner to outer):",
        "  1. dev.trace.left 1.0.0 [left]",
        "  2. dev.trace.right 1.0.0 [right]  (excluded by the planner)",
        "  3. dev.trace.pair 1.0.0 [pair]  (excluded by the planner)",
        "targets:",
        f"  {CONTEXT}",
        "    override contracts.py: dev.trace.left",
        "exclusions and conflicts:",
        "  excluded dev.trace.pair: excluded_requirement: requires dev.trace.right, which is "
        "disabled for this boot",
        f"  excluded dev.trace.right: conflict: dev.trace.left also overrides {CONTEXT}."
        "contracts and dev.trace.right does not require it",
    ]

    validated = cli("validate", pair, "--plugins-root", root)
    assert validated.returncode == 1
    conflict = f"error: excluded dev.trace.right: conflict: dev.trace.left also overrides {CONTEXT}"
    assert conflict in validated.stdout
