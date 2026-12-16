"""The three Day-0 prerequisites installed by the runtime finder, not the compiled workspace.

A fresh interpreter plans `plugins/{scope,model,language}` against this repository, installs
the finder, eagerly imports every target, then serves the real application over a temporary
data root with a mocked model transport. A command stands in for a dependent plugin: inside
its operation it reads the scope, the configured language and makes one plugin model call.
"""

import json
from pathlib import Path

from test_plugins2_fakes import REPOSITORY, run_python

_SCRIPT = """
    import asyncio
    import json
    import sys
    from pathlib import Path

    from backend_logic.plugins.inject.finder.run import run as install
    from backend_logic.plugins.inject.load.run import run as load
    from backend_logic.plugins.inject.plan.contracts import Input as PlanInput
    from backend_logic.plugins.inject.plan.run import run as plan
    from backend_logic.plugins.journal.sink import JournalSink
    from backend_logic.plugins.ordering.contracts import Candidate
    from backend_logic.plugins.ordering.contracts import Input as OrderingInput
    from backend_logic.plugins.ordering.run import run as order
    from backend_logic.plugins.package.admit.run import run as admit

    core = Path(sys.argv[1])
    data_root = Path(sys.argv[2])
    packages = [admit(core / "plugins" / name) for name in ("scope", "model", "language")]
    ordering = order(
        OrderingInput(
            candidates=tuple(
                Candidate(manifest=item.manifest, rank=rank) for rank, item in enumerate(packages)
            ),
            disabled=frozenset(),
        )
    )
    by_id = {item.manifest.plugin_id: item for item in packages}
    injection = plan(
        PlanInput(
            core_root=core,
            packages=tuple(by_id[plugin_id] for plugin_id in ordering.ordered),
            loaded_modules=frozenset(sys.modules),
        )
    )
    assert not injection.excluded, injection.excluded
    loaded = load(install(injection, events=JournalSink(data_root)))
    assert type(loaded).__name__ == "Imported", loaded

    import httpx

    from backend_frontend.http.server import open_app
    from backend_logic.commands.contracts import (
        Command, CommandName, Descriptor, LocalizedTerms, LocalizedText, ResultKind,
    )
    from backend_logic.commands.registry import run as registering
    from backend_logic.extensions.language import configured
    from backend_logic.extensions.model import Request, call_json
    from backend_logic.extensions.scope import current
    from backend_logic.plugins.contracts import PluginId

    caller = PluginId("dev.alex-tavern.day0-runtime")
    bodies = []

    def handle_model(request):
        bodies.append(request.content.decode())
        content = json.dumps({"speech": "Hello there."})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async def handler(request, context):
        scope = current()
        answer = await call_json(
            Request(
                [{"role": "user", "content": "Ana says: hello there"}],
                {"name": "fix", "schema": {"type": "object"}},
            ),
            plugin_id=caller,
        )
        return {
            "kind": scope.kind,
            "turn": scope.turn_number,
            "same_operation": scope.operation_id == context.operation_id,
            "language": configured(),
            "answer": answer,
        }

    text = LocalizedText("Probe", "Probe")
    descriptor = Descriptor(
        CommandName("probe"), text, text, "eye", LocalizedTerms((), ()),
        LocalizedTerms((), ()), (), ResultKind("dev.alex-tavern.day0-runtime/probe"),
    )
    registering.run = lambda: (Command(caller, "Probe", "1.0.0", descriptor, handler),)

    async def main():
        async with (
            open_app(
                data_root=data_root,
                client_factory=lambda: httpx.AsyncClient(
                    transport=httpx.MockTransport(handle_model)
                ),
            ) as app,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://t"
            ) as api,
        ):
            token = (await api.get("/bootstrap")).json()["access_token"]
            headers = {"X-Tavern-Token": token}
            started = await api.post(
                "/session/start",
                json={
                    "characters": {
                        "C1": {
                            "mind": {"name": "Ana", "personality": "calm"},
                            "body": {"name": "Ana"},
                        }
                    },
                    "scene": {
                        "location": "A tavern",
                        "time_of_day": "evening",
                        "present_characters": ["C1", "Player"],
                    },
                    "controlled_character_id": "C1",
                },
                headers=headers,
            )
            session_id = started.json()["session_id"]
            executed = await api.post(
                f"/session/{session_id}/commands/probe", json={}, headers=headers
            )
            return executed.status_code, executed.json()

    status, body = asyncio.run(main())
    application = sys.modules["backend_logic.runtime.application.run"]
    print(json.dumps({
        "status": status,
        "result": body.get("result"),
        "requests": len(bodies),
        "application_run": application.run.__module__,
    }))
"""


def test_the_runtime_finder_serves_scope_model_and_language_together(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    data_root.mkdir()
    observed = json.loads(
        run_python(_SCRIPT, path_root=REPOSITORY, arguments=[str(REPOSITORY), str(data_root)])
    )

    assert observed["status"] == 200, observed
    assert observed["result"] == {
        "kind": "command",
        "turn": 1,
        "same_operation": True,
        "language": "Portuguese",
        "answer": {"speech": "Hello there."},
    }
    assert observed["requests"] == 1
    # The outermost wrapper (language, planned after model) is what importers receive.
    assert observed["application_run"].endswith("run__wrap__language")
