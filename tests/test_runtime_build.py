from pathlib import Path

from backend_logic.runtime.build.contracts import UNKNOWN_COMMIT, BuildInput
from backend_logic.runtime.build.run import run

SHA = "0123456789abcdef0123456789abcdef01234567"


def _repo(root: Path, head: str, refs: dict[str, str] | None = None) -> None:
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "HEAD").write_text(head + "\n")
    for ref, value in (refs or {}).items():
        target = root / ".git" / ref
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value + "\n")


def _input(root: Path, debug: str = "") -> BuildInput:
    return BuildInput(repo_root=root, stamp_dirs=(root,), debug_env=debug)


def test_checkout_reports_the_branch_head(tmp_path: Path) -> None:
    _repo(tmp_path, "ref: refs/heads/main", {"refs/heads/main": SHA})
    assert run(_input(tmp_path)).commit == SHA


def test_detached_head_and_packed_refs(tmp_path: Path) -> None:
    _repo(tmp_path, SHA)
    assert run(_input(tmp_path)).commit == SHA
    packed = tmp_path / "packed"
    _repo(packed, "ref: refs/heads/main")
    (packed / ".git" / "packed-refs").write_text(f"# pack\n{SHA} refs/heads/main\n")
    assert run(_input(packed)).commit == SHA


def test_a_stamp_is_used_only_without_a_repository(tmp_path: Path) -> None:
    (tmp_path / "version.txt").write_text("stamped\n")
    assert run(_input(tmp_path)).commit == "stamped"
    _repo(tmp_path, "ref: refs/heads/none")
    assert run(_input(tmp_path)).commit == UNKNOWN_COMMIT


def test_nothing_identifying_the_build_is_unknown(tmp_path: Path) -> None:
    assert run(_input(tmp_path)).commit == UNKNOWN_COMMIT


def test_debug_flag_follows_the_environment_value(tmp_path: Path) -> None:
    assert not run(_input(tmp_path, "")).debug
    assert run(_input(tmp_path, " Yes ")).debug
    assert not run(_input(tmp_path, "0")).debug
