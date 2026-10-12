"""Evidence output cannot overwrite owner state or existing artifacts."""

from pathlib import Path

import pytest

from src.paths import DATA_DIR
from tools.replay_call import _parse_args, _write_evidence


def test_output_rejects_runtime_data_before_execution() -> None:
    with pytest.raises(SystemExit):
        _parse_args(
            [
                "--session-id",
                "source",
                "--agent",
                "narrator",
                "--execute",
                "--output",
                str(DATA_DIR / "config.json"),
            ]
        )


def test_output_rejects_existing_before_execution(tmp_path: Path) -> None:
    output = tmp_path / "evidence.json"
    output.write_text("existing", encoding="utf-8")
    with pytest.raises(SystemExit):
        _parse_args(
            [
                "--session-id",
                "source",
                "--agent",
                "narrator",
                "--execute",
                "--output",
                str(output),
            ]
        )
    assert output.read_text() == "existing"


def test_evidence_published_atomically_no_overwrite(tmp_path: Path) -> None:
    output = tmp_path / "evidence.json"
    _write_evidence(output, '{"ok": true}\n')
    assert output.read_text() == '{"ok": true}\n'
    assert output.stat().st_mode & 0o077 == 0
    with pytest.raises(ValueError, match="already exists"):
        _write_evidence(output, "overwrite")
    assert list(tmp_path.iterdir()) == [output]
