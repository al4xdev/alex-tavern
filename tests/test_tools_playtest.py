"""Standalone playtest harness end to end: isolated app over ASGI, fake model, real stack.

Then the offline tools that read its exports (transcript, memory localization, replay
tape) run on the same evidence, so every consumer reads the actual journal/state format.
"""

import argparse
import json
from pathlib import Path

import analyze_memory_run
import playtest_harness
import pytest
import render_transcript
import replay_llm
from playtest_http import PlaytestConfigurationError
from tool_evidence import read_journal, session_files
from tools_fakes import BRUNO_SPEECH, fake_model_client, start_body


def _scenario(tmp_path: Path) -> Path:
    body = start_body()
    path = tmp_path / "scenario.json"
    path.write_text(
        json.dumps(
            {
                "name": "ana-bruno",
                "description": "Offline harness rehearsal.",
                "narrator_directives": "Keep scenes grounded.",
                "session_config": {
                    "controlled_character_id": body["controlled_character_id"],
                    "characters": body["characters"],
                    "scene": body["scene"],
                },
                "events": [
                    {"type": "turn", "speech": "Boa noite, Bruno.", "force_speaker": "C2"},
                    {
                        "type": "recall_check",
                        "speech": "Qual era a chave?",
                        "force_speaker": "C2",
                        "prompt_patterns": ["ORQUIDEA-741"],
                        "reply_patterns": ["ORQUIDEA-741"],
                    },
                    {
                        "type": "routing_check",
                        "speech": "Alguém me ouve?",
                        "expected_speakers": ["C2"],
                    },
                    {"type": "suggest"},
                    {"type": "undo"},
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def _args(scenario: Path, output: Path) -> argparse.Namespace:
    return argparse.Namespace(
        scenarios=[scenario],
        llm_host="http://127.0.0.1:8888",
        provider=None,
        app_url=None,
        model_label="fake",
        repeat=1,
        max_in_flight=1,
        output_dir=output,
        language="Português",
        context_max=65536,
        llm_timeout=30.0,
    )


async def test_standalone_suite_and_offline_consumers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    scenario_path = _scenario(tmp_path)
    run_dir = playtest_harness.prepare_output_dir(tmp_path / "run")
    scenario = playtest_harness.load_scenario(scenario_path)
    status = await playtest_harness.run_standalone(
        _args(scenario_path, run_dir),
        [scenario],
        [scenario_path],
        run_dir,
        client_factory=fake_model_client,
    )
    manifest = json.loads((run_dir / "playtest-results.json").read_text(encoding="utf-8"))
    assert status == 0, manifest["runs"]
    assert manifest["provider"] == "llama_cpp"
    assert manifest["llm_host"] == "http://127.0.0.1:8888/v1"
    assert manifest["execution_mode"] == "standalone"
    (run,) = manifest["runs"]
    assert "error" not in run
    assert [event["type"] for event in run["events"]] == [
        "turn",
        "recall_check",
        "routing_check",
        "suggest",
        "undo",
    ]
    recall = run["events"][1]["recall"]
    assert recall["passed"] is True and recall["character_calls"] >= 1
    routing = run["events"][2]["routing"]
    assert routing["localization"] == "expected_speaker_responded"
    analysis = run["analysis"]
    assert analysis["llm_calls"] > 0 and analysis["llm_errors"] == 0
    assert analysis["operator_ontology_hits"] == 0
    assert analysis["structural_sweep"].startswith("skipped")
    assert run["invariant_violations"] == []
    assert run["whisper_leak_records"] == []
    # Undo removed the last input: the final snapshot has one input fewer than before it.
    assert run["final_state"]["history_turns"] == run["events"][4]["before"]["history_turns"][:-1]
    report = (run_dir / "playtest-report.md").read_text(encoding="utf-8")
    assert "ana-bruno" in report
    assert json.loads(capsys.readouterr().out)["failed_runs"] == 0
    # The app's own data root stays separate from the exported evidence.
    session_id = run["session_id"]
    exported = run_dir / "sessions" / session_id
    assert (run_dir / "runtime" / "sessions" / session_id / "state.json").exists()
    journal = await read_journal(session_files(exported / "debug.jsonl"))
    assert any(line.get("agent") == "turn_input" for line in journal)
    config = json.loads((run_dir / "app-config.json").read_text(encoding="utf-8"))
    assert set(config) == {"provider", "model", "api_base"}

    transcript = await render_transcript.render(run_dir)
    assert "Bruno" in transcript and "### Turno 1" in transcript
    assert "C1" not in transcript and "C2" not in transcript

    ((sid, analyses),) = await analyze_memory_run.analyze_run(
        run_dir, ["ORQUIDEA-741", "NUNCA-DITO"], 65536, 512
    )
    assert sid == session_id
    found, missing = analyses
    assert found["localization"] == "sem perda: o marcador sobreviveu às quatro camadas"
    assert str(missing["localization"]).startswith("CAMADA 1")
    assert "Marcador: ORQUIDEA-741" in analyze_memory_run.render_text(sid, analyses)

    entries = await replay_llm.load_replay_entries(exported / "debug.jsonl")
    assert entries and any(entry.response.find(BRUNO_SPEECH) >= 0 for entry in entries)
    assert {entry.response_format_type for entry in entries} == {"json_schema"}


def test_scenario_validation_rejects_bad_events(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    for events, message in (
        ([{"type": "turn"}], "needs speech"),
        ([{"type": "turn", "skip": True, "speech": "x"}], "skip cannot"),
        ([{"type": "routing_check", "speech": "x", "force_speaker": "C2"}], "must not force"),
        ([{"type": "recall_check", "speech": "x", "force_speaker": "C2"}], "at least one"),
        (
            [
                {
                    "type": "recall_check",
                    "speech": "x",
                    "force_speaker": "C2",
                    "reply_patterns": ["("],
                }
            ],
            "invalid regex",
        ),
        ([{"type": "dance"}], "unsupported type"),
        ([], "non-empty array"),
    ):
        path.write_text(
            json.dumps({"name": "bad", "description": "d", "events": events}), encoding="utf-8"
        )
        with pytest.raises(PlaytestConfigurationError, match=message):
            playtest_harness.load_scenario(path)


def test_bundled_scenarios_load_and_output_dir_is_guarded(tmp_path: Path) -> None:
    paths = sorted(playtest_harness.DEFAULT_SCENARIO_DIR.glob("*.json"))
    assert len(paths) == 8
    for path in paths:
        playtest_harness.load_scenario(path)
    existing = tmp_path / "exists"
    existing.mkdir()
    with pytest.raises(PlaytestConfigurationError, match="already exists"):
        playtest_harness.prepare_output_dir(existing)
    real = Path(playtest_harness.__file__).resolve().parents[1] / ".data" / "x"
    with pytest.raises(PlaytestConfigurationError, match="real data"):
        playtest_harness.prepare_output_dir(real)


async def test_standalone_refuses_other_providers(tmp_path: Path) -> None:
    scenario_path = _scenario(tmp_path)
    run_dir = playtest_harness.prepare_output_dir(tmp_path / "run")
    args = _args(scenario_path, run_dir)
    args.provider = "deepseek"
    with pytest.raises(PlaytestConfigurationError, match="--app-url"):
        await playtest_harness.run_standalone(
            args, [], [scenario_path], run_dir, client_factory=fake_model_client
        )
