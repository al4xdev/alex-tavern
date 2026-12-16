"""Plugin boot end to end, each boot in a fresh interpreter over a miniature core.

Covers pointers to cached packages, exclusions with reasons, the eager-import boot blame
cycle (accumulating per activation fingerprint), the wrapper signature check failing boot,
setting defaults and the refusal of targets imported before injection.
"""

import json
from pathlib import Path

from test_plugins2_fakes import FixturePlugin, alpha, fake_core, install, run_python

from backend_logic.plugins.boot.blame.contracts import BLAME_PATH

_BOOT = """
    import json
    import sys
    from pathlib import Path

    from backend_logic.plugins.boot.contracts import BootRetry, Input
    from backend_logic.plugins.boot.run import run as boot

    for name in sys.argv[3:]:
        __import__(name)
    outcome = boot(Input(data_root=Path(sys.argv[2]), core_root=Path(sys.argv[1])))
    disabled = {
        plugin_id: [exclusion.kind, exclusion.message]
        for plugin_id, exclusion in outcome.disabled_for_boot.items()
    }
    if isinstance(outcome, BootRetry):
        blame = outcome.blame
        summary = {
            "kind": "retry",
            "blamed": list(blame.blamed),
            "module": blame.module,
            "location": blame.location,
            "message": blame.message,
        }
    else:
        from backend_logic.demo.consumer import observe

        summary = {
            "kind": "report",
            "loaded": [item.package.manifest.plugin_id for item in outcome.loaded],
            "ignored": list(outcome.ignored_pointer_files),
            "plain": observe()["plain"],
        }
    summary["disabled"] = disabled
    summary["fingerprint"] = outcome.fingerprint
    print(json.dumps(summary, sort_keys=True))
"""

_CRASH = FixturePlugin(
    plugin_id="fixture.crash",
    namespace="crash",
    version="1.0.0",
    injections=[{"target": "backend_logic.demo.greet", "mode": "wrap"}],
    files={
        "backend_logic/demo/greet/wrap.py": """
            raise RuntimeError("boom at import")
        """
    },
)

_BAD_SIGNATURE = FixturePlugin(
    plugin_id="fixture.bad-signature",
    namespace="bad_signature",
    version="1.0.0",
    injections=[{"target": "backend_logic.demo.fetch", "mode": "wrap"}],
    files={
        "backend_logic/demo/fetch/wrap.py": """
            def wrap(original_run):
                async def run(key, extra=0):
                    return await original_run(key)

                return run
        """
    },
)

_DEPENDENT = FixturePlugin(
    plugin_id="fixture.dependent",
    namespace="dependent",
    version="1.0.0",
    requires=[{"id": "fixture.crash", "version": "*"}],
    injections=[],
    files={},
)

_SETTINGS = FixturePlugin(
    plugin_id="fixture.settings",
    namespace="settings",
    version="1.0.0",
    injections=[],
    files={"frontend/main.js": "export function activate(sdk) {}\n"},
    settings=[
        {"key": "enabled", "type": "boolean", "label": {"en": "On"}, "default": True},
        {"key": "verbose", "type": "boolean", "label": {"en": "Verbose"}, "default": False},
    ],
)


def _boot(core: Path, data_root: Path, *preimported: str) -> dict[str, object]:
    output = run_python(_BOOT, path_root=core, arguments=[str(core), str(data_root), *preimported])
    summary = json.loads(output)
    assert isinstance(summary, dict)
    return summary


def _events(data_root: Path) -> list[tuple[str, str]]:
    lines = (data_root / "plugins" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    return [(record["plugin_id"], record["event"]) for record in records]


def test_boot_blame_retries_until_every_failing_plugin_is_excluded(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    data_root = tmp_path / "data"
    data_root.mkdir()
    scratch = tmp_path / "scratch"
    for rank, plugin in enumerate((alpha(), _CRASH, _BAD_SIGNATURE, _DEPENDENT, _SETTINGS)):
        install(data_root, plugin, order=rank, scratch=scratch)
    started = data_root / "plugins" / "started"
    (started / "fixture.broken.json").write_text('{"plugin_id": "fixture.broken"}', "utf-8")
    (started / "Not An Id.json").write_text("{}", "utf-8")
    config = data_root / "plugins" / "config" / "fixture.settings.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"verbose": True}), "utf-8")

    first = _boot(core, data_root)
    assert first["kind"] == "retry"
    assert first["blamed"] == ["fixture.crash"]
    assert first["module"] == "backend_logic.demo.greet.run"
    assert first["location"] == "backend_logic/demo/greet/wrap.py:1"
    assert first["message"] == "RuntimeError: boom at import"
    assert (data_root / BLAME_PATH).is_file()

    second = _boot(core, data_root)
    assert second["kind"] == "retry"
    assert second["fingerprint"] == first["fingerprint"]
    assert second["blamed"] == ["fixture.bad-signature"]
    assert "parameters" in str(second["message"])

    third = _boot(core, data_root)
    assert third["kind"] == "report"
    assert third["loaded"] == ["fixture.alpha", "fixture.settings"]
    assert third["plain"] == "alpha[Hello, Ana!]"
    assert third["ignored"] == ["Not An Id.json"]
    disabled = third["disabled"]
    assert isinstance(disabled, dict)
    assert {key: value[0] for key, value in disabled.items()} == {
        "fixture.broken": "invalid_pointer",
        "fixture.crash": "boot_blame",
        "fixture.bad-signature": "boot_blame",
        "fixture.dependent": "excluded_requirement",
    }
    assert "boom at import" in disabled["fixture.crash"][1]
    assert "wrap.py:1" in disabled["fixture.crash"][1]
    assert "differ from the original" in disabled["fixture.bad-signature"][1]
    # Defaults fill only missing keys; a stored choice is kept.
    assert json.loads(config.read_text("utf-8")) == {"verbose": True, "enabled": True}

    events = _events(data_root)
    assert events.count(("fixture.crash", "boot_blame")) == 1
    assert events.count(("fixture.bad-signature", "boot_blame")) == 1
    assert ("fixture.alpha", "loaded") in events and ("fixture.settings", "loaded") in events
    assert ("fixture.dependent", "disabled_for_boot") in events

    # An activation change (here a re-order) is a new fingerprint: blamed plugins get a
    # fresh chance, and the crashing one is blamed again.
    pointer = started / "fixture.crash.json"
    document = json.loads(pointer.read_text("utf-8"))
    document["order"] = 9
    pointer.write_text(json.dumps(document), "utf-8")
    fourth = _boot(core, data_root)
    assert fourth["kind"] == "retry"
    assert fourth["fingerprint"] != first["fingerprint"]
    assert fourth["blamed"] == ["fixture.crash"]


def test_cached_package_must_match_its_pointer(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    data_root = tmp_path / "data"
    data_root.mkdir()
    install(data_root, alpha(), order=0, scratch=tmp_path / "scratch")
    pointer = data_root / "plugins" / "started" / "fixture.alpha.json"
    document = json.loads(pointer.read_text("utf-8"))
    document["sha256"] = "0" * 64
    pointer.write_text(json.dumps(document), "utf-8")
    report = _boot(core, data_root)
    assert report["kind"] == "report" and report["loaded"] == []
    disabled = report["disabled"]
    assert isinstance(disabled, dict)
    assert disabled["fixture.alpha"][0] == "invalid_package"
    assert report["plain"] == "Hello, Ana!"


def test_targets_imported_before_boot_are_refused(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    data_root = tmp_path / "data"
    data_root.mkdir()
    install(data_root, alpha(), order=0, scratch=tmp_path / "scratch")
    report = _boot(core, data_root, "backend_logic.demo.greet.run")
    assert report["kind"] == "report" and report["loaded"] == []
    disabled = report["disabled"]
    assert isinstance(disabled, dict)
    assert disabled["fixture.alpha"][0] == "already_imported"


_INSTALL_AFTER_IMPORT = """
    import sys
    from pathlib import Path

    from backend_logic.plugins.inject.contracts import InjectionInstallError
    from backend_logic.plugins.inject.finder.run import run as install
    from backend_logic.plugins.inject.plan.contracts import Input
    from backend_logic.plugins.inject.plan.run import run as plan
    from backend_logic.plugins.journal.sink import JournalSink
    from backend_logic.plugins.package.admit.run import run as admit

    core, package, data = (Path(item) for item in sys.argv[1:4])
    planned = plan(Input(core_root=core, packages=(admit(package),), loaded_modules=frozenset()))
    import backend_logic.demo.greet.run  # after planning, before installing

    try:
        install(planned, events=JournalSink(data))
    except InjectionInstallError as error:
        print(error)
    else:
        raise SystemExit("installed over an imported target")
    assert not any(type(finder).__name__ == "InjectionFinder" for finder in sys.meta_path)
"""


def test_finder_refuses_a_plan_whose_targets_were_imported_meanwhile(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    package = alpha().write(tmp_path / "alpha")
    data_root = tmp_path / "data"
    data_root.mkdir()
    output = run_python(
        _INSTALL_AFTER_IMPORT,
        path_root=core,
        arguments=[str(core), str(package), str(data_root)],
    )
    assert "imported before injection: backend_logic.demo.greet.run" in output


def test_plugin_environment_is_importable_by_plugin_code(tmp_path: Path) -> None:
    core = fake_core(tmp_path / "core")
    data_root = tmp_path / "data"
    environment = data_root / "plugins" / "environment"
    environment.mkdir(parents=True)
    (environment / "fixture_wheel.py").write_text("SUFFIX = '+wheel'\n", "utf-8")
    with_dependency = FixturePlugin(
        plugin_id="fixture.with-dependency",
        namespace="with_dependency",
        version="1.0.0",
        injections=[{"target": "backend_logic.demo.greet", "mode": "wrap"}],
        files={
            "backend_logic/demo/greet/wrap.py": """
                from fixture_wheel import SUFFIX


                def wrap(original_run):
                    def run(initial, *, shout=False):
                        return original_run(initial, shout=shout) + SUFFIX

                    return run
            """
        },
    )
    install(data_root, with_dependency, order=0, scratch=tmp_path / "scratch")
    report = _boot(core, data_root)
    assert report["kind"] == "report"
    assert report["plain"] == "Hello, Ana!+wheel"
