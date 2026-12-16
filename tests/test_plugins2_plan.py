"""Plan order (requirements, hints, Experience order, id) and plan validation.

Planning reads only the core tree on disk; nothing here imports a target.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from test_plugins2_fakes import FixturePlugin, admitted, alpha, beta, fake_core

from backend_logic.plugins.contracts import Exclusion, PluginId
from backend_logic.plugins.inject.contracts import InjectionPlan
from backend_logic.plugins.inject.plan.contracts import Input as PlanInput
from backend_logic.plugins.inject.plan.run import run as plan
from backend_logic.plugins.ordering.contracts import Candidate, Output
from backend_logic.plugins.ordering.contracts import Input as OrderingInput
from backend_logic.plugins.ordering.run import run as order
from backend_logic.plugins.package.manifest.run import run as decode_manifest


def _plugin(
    plugin_id: str,
    *,
    version: str = "1.0.0",
    requires: Sequence[tuple[str, str]] = (),
    before: Sequence[str] = (),
    after: Sequence[str] = (),
    injections: Sequence[Mapping[str, str]] = (),
    files: Mapping[str, str] | None = None,
) -> FixturePlugin:
    return FixturePlugin(
        plugin_id=plugin_id,
        namespace=plugin_id.split(".")[-1].replace("-", "_"),
        version=version,
        requires=[{"id": item, "version": constraint} for item, constraint in requires],
        order={"before": list(before), "after": list(after)},
        injections=injections,
        files=files or {},
    )


def _order(*ranked: tuple[FixturePlugin, int], disabled: Sequence[str] = ()) -> Output:
    return order(
        OrderingInput(
            candidates=tuple(
                Candidate(manifest=decode_manifest(plugin.manifest()), rank=rank)
                for plugin, rank in ranked
            ),
            disabled=frozenset(PluginId(item) for item in disabled),
        )
    )


def _kinds(excluded: Mapping[PluginId, Exclusion]) -> dict[str, str]:
    return {plugin_id: exclusion.kind for plugin_id, exclusion in excluded.items()}


def test_order_puts_requirements_first_then_hints_then_rank_then_id() -> None:
    output = _order(
        (_plugin("p.base"), 5),
        (_plugin("p.user", requires=[("p.base", "^1.0.0")]), 0),
        (_plugin("p.zeta"), 1),
        (_plugin("p.alpha"), 1),
        (_plugin("p.late", before=["p.zeta"]), 9),
    )
    # rank decides among free plugins (p.user must wait for p.base); equal ranks tie by id;
    # p.late is pulled before p.zeta by its hint despite its rank.
    assert output.ordered == ("p.alpha", "p.base", "p.user", "p.late", "p.zeta")
    assert output.excluded == {}


def test_hints_never_override_requirements_or_close_cycles() -> None:
    output = _order(
        (_plugin("p.base", after=["p.user"]), 0),
        (_plugin("p.user", requires=[("p.base", "*")]), 1),
        (_plugin("p.ghost", before=["p.missing"]), 2),
    )
    assert output.ordered == ("p.base", "p.user", "p.ghost")
    assert output.excluded == {}


def test_missing_incompatible_and_cyclic_requirements_exclude_with_reasons() -> None:
    output = _order(
        (_plugin("p.needs-missing", requires=[("p.absent", "*")]), 0),
        (_plugin("p.old", version="1.4.0"), 1),
        (_plugin("p.needs-new", requires=[("p.old", ">=2.0.0")]), 2),
        (_plugin("p.cycle-a", requires=[("p.cycle-b", "*")]), 3),
        (_plugin("p.cycle-b", requires=[("p.cycle-a", "*")]), 4),
        (_plugin("p.on-cycle", requires=[("p.cycle-a", "*")]), 5),
        (_plugin("p.on-cascade", requires=[("p.needs-new", "*")]), 6),
        (_plugin("p.on-disabled", requires=[("p.broken", "*")]), 7),
        disabled=["p.broken"],
    )
    assert output.ordered == ("p.old",)
    assert _kinds(output.excluded) == {
        "p.needs-missing": "missing_requirement",
        "p.needs-new": "incompatible_requirement",
        "p.cycle-a": "dependency_cycle",
        "p.cycle-b": "dependency_cycle",
        "p.on-cycle": "excluded_requirement",
        "p.on-cascade": "excluded_requirement",
        "p.on-disabled": "excluded_requirement",
    }
    assert "active version is 1.4.0" in output.excluded[PluginId("p.needs-new")].message


def _plan(
    core: Path, tmp: Path, *plugins: FixturePlugin, loaded: Sequence[str] = ()
) -> InjectionPlan:
    return plan(
        PlanInput(
            core_root=core,
            packages=tuple(admitted(plugin, tmp) for plugin in plugins),
            loaded_modules=frozenset(loaded),
        )
    )


_ADD_X = {"target": "backend_logic.extensions.x", "mode": "add"}
_X_FILES = {"backend_logic/extensions/x/__init__.py": ""}
_OVERRIDE_WORDS = {"target": "backend_logic.demo.greet", "mode": "override"}
_WORDS = {"backend_logic/demo/greet/words.py": "def salutation() -> str:\n    return 'Hi'\n"}


def test_two_adds_of_one_package_conflict(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    result = _plan(
        core,
        tmp_path / "packages",
        _plugin("p.first", injections=[_ADD_X], files=_X_FILES),
        _plugin("p.second", injections=[_ADD_X], files=_X_FILES),
    )
    assert [item.manifest.plugin_id for item in result.plugins] == ["p.first"]
    exclusion = result.excluded[PluginId("p.second")]
    assert exclusion.kind == "conflict" and "p.first already adds it" in exclusion.message


def test_same_override_file_conflicts_unless_one_requires_the_other(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    rival = _plan(
        core,
        tmp_path / "rival",
        _plugin("p.first", injections=[_OVERRIDE_WORDS], files=_WORDS),
        _plugin("p.second", injections=[_OVERRIDE_WORDS], files=_WORDS),
    )
    assert _kinds(rival.excluded) == {"p.second": "conflict"}

    dependent = _plan(
        core,
        tmp_path / "dependent",
        _plugin("p.first", injections=[_OVERRIDE_WORDS], files=_WORDS),
        _plugin(
            "p.second",
            requires=[("p.first", "*")],
            injections=[_OVERRIDE_WORDS],
            files={
                "backend_logic/demo/greet/words.py": "def salutation() -> str:\n    return 'Yo'\n"
            },
        ),
    )
    assert dependent.excluded == {}
    (override,) = dependent.overrides
    winner = override.winners()["words"]
    assert winner.is_relative_to(tmp_path / "dependent" / "p.second")


def test_targets_must_match_the_core_tree(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core", extra={"backend_logic/demo/plain/__init__.py": ""})
    result = _plan(
        core,
        tmp_path / "packages",
        _plugin(
            "p.add-existing",
            injections=[{"target": "backend_logic.demo.greet", "mode": "add"}],
            files={"backend_logic/demo/greet/__init__.py": ""},
        ),
        _plugin(
            "p.add-orphan",
            injections=[{"target": "backend_logic.nowhere.x", "mode": "add"}],
            files={"backend_logic/nowhere/x/__init__.py": ""},
        ),
        _plugin(
            "p.override-missing",
            injections=[_OVERRIDE_WORDS],
            files={"backend_logic/demo/greet/absent.py": ""},
        ),
        _plugin(
            "p.wrap-without-run",
            injections=[{"target": "backend_logic.demo.plain", "mode": "wrap"}],
            files={"backend_logic/demo/plain/wrap.py": "def wrap(original_run): ...\n"},
        ),
        _plugin(
            "p.wrap-added-unrequired",
            injections=[{"target": "backend_logic.extensions.alpha", "mode": "wrap"}],
            files={"backend_logic/extensions/alpha/wrap.py": "def wrap(original_run): ...\n"},
        ),
        alpha(),
    )
    assert _kinds(result.excluded) == {
        "p.add-existing": "invalid_target",
        "p.add-orphan": "invalid_target",
        "p.override-missing": "invalid_target",
        "p.wrap-without-run": "invalid_target",
        # alpha's add comes later in plan order and is not a requirement of this plugin.
        "p.wrap-added-unrequired": "invalid_target",
    }
    assert [item.manifest.plugin_id for item in result.plugins] == ["fixture.alpha"]


def test_added_packages_are_targets_for_plugins_that_require_their_owner(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    user = _plugin(
        "p.user",
        requires=[("fixture.alpha", "^1.0.0")],
        injections=[{"target": "backend_logic.extensions.alpha.sub", "mode": "add"}],
        files={"backend_logic/extensions/alpha/sub/__init__.py": ""},
    )
    result = _plan(core, tmp_path / "packages", alpha(), user)
    assert result.excluded == {}
    assert [add.target for add in result.adds] == [
        "backend_logic.extensions.alpha",
        "backend_logic.extensions.alpha.sub",
    ]


def test_modules_imported_before_injection_cannot_be_targets(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    result = _plan(
        core,
        tmp_path / "packages",
        alpha(),
        beta(),
        loaded=["backend_logic.demo.greet", "backend_logic.demo.greet.words"],
    )
    # alpha only wraps greet (its package may be loaded; `run` is not); beta overrides
    # a module that is already imported.
    assert _kinds(result.excluded) == {"fixture.beta": "already_imported"}

    wrapped_loaded = _plan(
        core, tmp_path / "again", alpha(), loaded=["backend_logic.demo.greet.run"]
    )
    assert _kinds(wrapped_loaded.excluded) == {"fixture.alpha": "already_imported"}


def test_namespaces_are_unique_among_planned_plugins(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    twin = FixturePlugin(
        plugin_id="fixture.twin",
        namespace="alpha",
        version="1.0.0",
        injections=[],
        files={},
    )
    result = _plan(core, tmp_path / "packages", alpha(), twin)
    assert _kinds(result.excluded) == {"fixture.twin": "duplicate_namespace"}


def test_ordering_rejects_duplicate_candidates() -> None:
    plugin = _plugin("p.same")
    with pytest.raises(ValueError, match="duplicate plugin candidate"):
        _order((plugin, 0), (plugin, 1))
