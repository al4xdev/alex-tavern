"""The bundled catalog (`plugins/`) as shipped: first start, boot plan and frontend entries.

First start runs the production bootstrap over the repository catalog with a fake wheel
installer and a temporary data root. The boot plan is computed with the boot pipeline's own
steps up to planning, against an empty import state: the test process has imported core
modules a real boot would not have, and the finder is never installed here.

The frontend-only plugins (`theme_creme`, `suggestion_preloader`) have no Python, so their
entry modules are exercised here with Node and a fake SDK; the compiled plugin workspace
does not contain `frontend/`.
"""

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_plugin_lifecycle_fakes import FakeWheels, spaces

from backend_logic.plugins.boot.contracts import Input as BootInput
from backend_logic.plugins.boot.pipeline import Pipe as BootPipe
from backend_logic.plugins.boot.pointers.run import run as read_pointers
from backend_logic.plugins.catalog.run import run as read_catalog
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.inject.plan.contracts import Input as PlanInput
from backend_logic.plugins.inject.plan.run import run as plan_injection
from backend_logic.runtime.bootstrap.catalog.installer import CatalogInstaller
from backend_logic.runtime.bootstrap.experience.contracts import Applied, Failure
from backend_logic.runtime.bootstrap.experience.run import run as bootstrap
from backend_logic.storage.files import FileStore, JsonValue

REPOSITORY = Path(__file__).resolve().parents[1]
CATALOG = REPOSITORY / "plugins"
DEFAULT_SET = (
    PluginId("dev.alex-tavern.scope"),
    PluginId("dev.alex-tavern.model"),
    PluginId("dev.alex-tavern.character-converter"),
    PluginId("dev.alex-tavern.theme-creme"),
    PluginId("dev.alex-tavern.suggestion-preloader"),
)


class _Reporter:
    def __init__(self) -> None:
        self.failures: list[Failure] = []

    def deferred(self, failure: Failure, *, cause: Exception) -> None:
        del cause
        self.failures.append(failure)


def _now() -> datetime:
    return datetime(2026, 12, 13, tzinfo=UTC)


# First start and boot


def test_first_start_activates_the_default_experience_and_every_plugin_boots(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "data"
    data_root.mkdir()
    reporter = _Reporter()
    outcome = bootstrap(
        FileStore(data_root),
        installer=CatalogInstaller(
            data_root=data_root,
            catalog_root=CATALOG,
            spaces=spaces(data_root),
            environment=FakeWheels(),
        ),
        reporter=reporter,
        now=_now,
    )

    assert reporter.failures == []
    assert isinstance(outcome, Applied)
    assert outcome.marker.experience_id == "before_the_war"
    pointers = read_pointers(data_root)
    assert pointers.invalid == ()
    assert tuple(p.plugin_id for p in sorted(pointers.pointers, key=lambda p: p.order)) == (
        DEFAULT_SET
    )

    boot = (
        BootPipe.get(BootInput(data_root=data_root, core_root=REPOSITORY))
        .read_pointers()
        .read_blame()
        .admit_packages()
        .exclude_blamed()
        .order_plugins()
    )
    assert dict(boot.container.disabled) == {}
    ordered = boot.container.ordered
    assert ordered == DEFAULT_SET
    plan = plan_injection(
        PlanInput(
            core_root=REPOSITORY,
            packages=tuple(boot.container.admitted[plugin_id].package for plugin_id in ordered),
            loaded_modules=frozenset(),
        )
    )
    assert dict(plan.excluded) == {}
    registry = next(wrap for wrap in plan.wraps if wrap.target == "backend_logic.commands.registry")
    assert [layer.namespace for layer in registry.layers] == ["character_converter"]
    frontends = {
        plugin_id: boot.container.admitted[plugin_id].package.manifest.frontend
        for plugin_id in ordered
    }
    assert {plugin_id for plugin_id, entry in frontends.items() if entry is not None} == {
        "dev.alex-tavern.theme-creme",
        "dev.alex-tavern.suggestion-preloader",
    }


def test_every_bundled_experience_resolves_and_lists_requirements_first() -> None:
    catalog = read_catalog(CATALOG)
    releases = {release.manifest.plugin_id: release for release in catalog.releases}
    assert catalog.experiences
    for bundled in catalog.experiences:
        listed: list[PluginId] = []
        for item in bundled.experience.plugins:
            # A null version follows the bundled release, so the Experience never pins a
            # version the catalog no longer ships.
            assert item.version is None, (bundled.experience.experience_id, item.plugin_id)
            release = releases.get(item.plugin_id)
            assert release is not None, (bundled.experience.experience_id, item.plugin_id)
            for requirement in release.manifest.requires:
                assert requirement.plugin_id in listed, (
                    bundled.experience.experience_id,
                    item.plugin_id,
                    requirement.plugin_id,
                )
                assert requirement.constraint.satisfied_by(
                    releases[requirement.plugin_id].manifest.version
                )
            listed.append(item.plugin_id)


# Frontend entries (Node)


def _node(script: str) -> JsonValue:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to exercise frontend plugin modules")
    completed = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    decoded: JsonValue = json.loads(completed.stdout)
    return decoded


def _module_url(relative: str) -> str:
    return (CATALOG / relative).as_uri()


_PRELOADER_HARNESS = """
import { activate, createPreloader } from %(url)s;

function fakeSdk(answers) {
    const log = [];
    const sdk = {
        hooks: {},
        hook(name, handler) { this.hooks[name] = handler; },
        api: {
            suggest(sessionId) {
                log.push(['suggest', sessionId]);
                const answer = answers.shift();
                return new Promise((resolve, reject) => {
                    sdk.settle = () => answer instanceof Error ? reject(answer) : resolve(answer);
                });
            },
        },
        ui: {
            renderSuggestions(items) { log.push(['render', items.map((item) => item.speech)]); },
            setSuggestionsLoading(on) { log.push(['loading', on]); },
        },
        observe(permission, details) { log.push(['observe', permission, details.error]); },
    };
    return { sdk, log };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const out = {};

{
    // activate registers one observer that hands back the very same turn object.
    const { sdk, log } = fakeSdk([{ suggestions: [{ speech: 'a' }] }]);
    activate(sdk);
    const turn = { beats: [] };
    const state = { sessionId: 's1' };
    const returned = sdk.hooks['turn.output'](turn, { state });
    out.sameTurn = returned === turn;
    out.beforeSchedule = log.length;
    await flush();
    sdk.settle();
    await flush();
    out.single = log;
}

{
    // Turns committed while a request runs collapse into one follow-up for the newest.
    const { sdk, log } = fakeSdk([
        { suggestions: [{ speech: 'stale' }] },
        { suggestions: [{ speech: 'fresh' }] },
    ]);
    const onTurn = createPreloader(sdk);
    const state = { sessionId: 's1' };
    onTurn({}, { state });
    await flush();
    onTurn({}, { state });
    onTurn({}, { state });
    sdk.settle();
    await flush();
    sdk.settle();
    await flush();
    out.collapsed = log;
}

{
    // A session switch drops the result; a failure is journaled, never rendered.
    const { sdk, log } = fakeSdk([{ suggestions: [{ speech: 'other' }] }, new Error('boom')]);
    const onTurn = createPreloader(sdk);
    const state = { sessionId: 's1' };
    onTurn({}, { state });
    await flush();
    state.sessionId = 's2';
    sdk.settle();
    await flush();
    onTurn({}, { state });
    await flush();
    sdk.settle();
    await flush();
    onTurn({}, { state: {} });
    await flush();
    out.switched = log;
}

console.log(JSON.stringify(out));
"""


def test_suggestion_preloader_preloads_off_the_render_path_and_drops_stale_results() -> None:
    url = json.dumps(_module_url("suggestion_preloader/frontend/index.js"))
    result = _node(_PRELOADER_HARNESS % {"url": url})
    assert isinstance(result, dict)
    assert result["sameTurn"] is True
    # Nothing runs before the handler returned: rendering never waits on the model call.
    assert result["beforeSchedule"] == 0
    assert result["single"] == [
        ["loading", True],
        ["suggest", "s1"],
        ["render", ["a"]],
        ["loading", False],
    ]
    assert result["collapsed"] == [
        ["loading", True],
        ["suggest", "s1"],
        # The stale answer is dropped; one follow-up serves the newest turn.
        ["loading", True],
        ["suggest", "s1"],
        ["render", ["fresh"]],
        ["loading", False],
    ]
    assert result["switched"] == [
        ["loading", True],
        ["suggest", "s1"],
        ["loading", False],
        ["loading", True],
        ["suggest", "s2"],
        ["observe", "frontend.suggest.preload-error", "Error: boom"],
        ["loading", False],
    ]


_THEME_HARNESS = """
import { activate, stylesheetUrl } from %(url)s;

const head = [];
const listeners = [];
const document = {
    getElementById(id) {
        const found = head.find((element) => element.id === id);
        return found ? { remove() { head.splice(head.indexOf(found), 1); } } : null;
    },
    createElement(tag) {
        return {
            tag,
            addEventListener(name, handler) { listeners.push([this, name, handler]); },
        };
    },
    head: { append(element) { head.push(element); } },
};
const observed = [];
const sdk = {
    unsafe: { document },
    observe(permission, details) { observed.push([permission, details.action]); },
};

const settle = (name) => {
    const pending = listeners.splice(0);
    for (const [, event, handler] of pending) if (event === name) handler();
};

const first = activate(sdk);
settle('load');
await first;
const second = activate(sdk);
settle('load');
await second;

let failed = null;
const third = activate(sdk);
settle('error');
try { await third; } catch (error) { failed = String(error); }

console.log(JSON.stringify({
    links: head.map((element) => [element.tag, element.rel, element.id]),
    href: head[0].href,
    observed,
    failed,
    versioned: stylesheetUrl('http://t/plugins/assets/x/frontend/index.js?v=2.0.0'),
}));
"""


def test_theme_creme_links_its_stylesheet_once_and_reports_a_failed_load() -> None:
    url = _module_url("theme_creme/frontend/index.js")
    result = _node(_THEME_HARNESS % {"url": json.dumps(url)})
    assert isinstance(result, dict)
    assert result["links"] == [["link", "stylesheet", "dev-alex-tavern-theme-creme"]]
    assert result["href"] == url.removesuffix("index.js") + "creme.css"
    assert result["observed"] == [["unsafe", "theme.stylesheet.link"]] * 3
    assert isinstance(result["failed"], str) and "Creme stylesheet failed" in result["failed"]
    # The sheet carries the entry's version query, so an update is never served stale.
    assert result["versioned"] == "http://t/plugins/assets/x/frontend/creme.css?v=2.0.0"


def _theme_css() -> str:
    return (CATALOG / "theme_creme" / "frontend" / "creme.css").read_text(encoding="utf-8")


def _core_css() -> str:
    return (REPOSITORY / "backend_frontend" / "static" / "style.css").read_text(encoding="utf-8")


def test_theme_creme_overrides_every_core_palette_variable() -> None:
    root = re.search(r":root \{(.*?)\n\}", _core_css(), re.DOTALL)
    assert root, "core style.css no longer has the expected :root block"
    core_variables = set(re.findall(r"(--[\w-]+):", root.group(1)))
    assert core_variables
    # Radii, fonts and motion are palette-neutral and intentionally inherited.
    neutral = {v for v in core_variables if re.match(r"--(radius|font|mono|dur|ease)", v)}
    themed = set(re.findall(r"(--[\w-]+):", _theme_css()))
    assert "color-scheme: light" in _theme_css()
    assert sorted(core_variables - neutral - themed) == []


def test_theme_creme_retints_every_core_rule_with_a_hardcoded_dark_color() -> None:
    stripped = re.sub(r"/\*.*?\*/", "", _core_css(), flags=re.DOTALL)
    theme = _theme_css()
    # White-on-accent and semantic-variable rules that stay correct on cream.
    allowed = {
        ".toggle input:checked + .toggle-track .toggle-thumb",
        ".session-incompatible-badge",
        ".whisper-popup",
        ".action-btn.whisper-active",
        ".char-id-badge",
        ".compaction-threshold input[type='range']::-webkit-slider-thumb",
        ".compaction-threshold input[type='range']::-moz-range-thumb",
    }
    missing: list[str] = []
    for block in re.finditer(r"([^{}]+)\{([^{}]*)\}", stripped):
        selector = " ".join(block.group(1).split())
        if selector.startswith((":root", "html", "@", "from", "to")):
            continue
        if re.fullmatch(r"[\d%, ]+", selector):
            continue  # keyframe steps; tinted keyframes are re-declared whole
        hardcoded = any(
            re.search(r"#[0-9a-fA-F]{3,8}|rgba?\(", declaration)
            and not re.fullmatch(r"\s*color:\s*#fff\s*", declaration)
            and "var(--" not in declaration
            for declaration in block.group(2).split(";")
        )
        if hardcoded and selector not in theme and selector not in allowed:
            missing.append(selector)
    assert missing == []
