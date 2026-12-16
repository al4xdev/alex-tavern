"""One-command parity run: drive ref and d, optional determinism controls, compare.

D/.venv/bin/python tools/parity/parity.py [--controls] [--scenario NAME ...]

All scenarios run by default (see drive.SCENARIOS); --scenario narrows drive and
compare to the named ones.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from runlock import runs_lock

HERE = Path(__file__).resolve().parent
REPORTS = HERE.parent.parent / ".dumps" / "parity"


def step(*args: str) -> None:
    print("+", " ".join(args), flush=True)
    subprocess.run([sys.executable, *args], check=True)


def _main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--controls",
        action="store_true",
        help="also run ref2/d2 and write ref-vs-ref and d-vs-d control reports",
    )
    parser.add_argument(
        "--scenario",
        action="append",
        choices=["core", "catalog", "turma", "roteiro", "longrun", "autocompact"],
        help="limit to these scenarios (repeatable); default: all",
    )
    args = parser.parse_args()
    controls: bool = args.controls
    chosen: list[str] | None = args.scenario
    only = [arg for name in chosen or [] for arg in ("--scenario", name)]
    step(str(HERE / "drive.py"), "ref", "d", *only)
    if controls:
        step(str(HERE / "drive.py"), "ref", "d", "--suffix", "2", *only)
        for side in ("ref", "d"):
            step(
                str(HERE / "compare.py"),
                "--left",
                side,
                "--right",
                f"{side}2",
                "--no-classify",
                *only,
                "--report",
                str(REPORTS / f"control_{side}_vs_{side}.md"),
            )
    step(str(HERE / "compare.py"), *only)


def main() -> None:
    with runs_lock():
        _main()


if __name__ == "__main__":
    main()
