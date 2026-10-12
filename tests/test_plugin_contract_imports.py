"""Reading the authoring contract must not import the FastAPI server stack."""

import os
import subprocess
import sys
from pathlib import Path


def test_contract_import_without_web_server_dependencies(tmp_path):
    program = """
import builtins
original = builtins.__import__
def guarded(name, *args, **kwargs):
    if name.split('.')[0] in ('fastapi', 'starlette'):
        raise AssertionError('authoring contract eagerly imported server dependencies')
    return original(name, *args, **kwargs)
builtins.__import__ = guarded
from src.plugins.contracts import exported_contract
from tools.plugin_author import validate_plugin
assert exported_contract()['schema_version'] == 2
print('contract import OK')
"""
    result = subprocess.run(
        [sys.executable, "-c", program],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "ROLEPLAY_DATA_DIR": str(tmp_path / "isolated")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "contract import OK" in result.stdout
