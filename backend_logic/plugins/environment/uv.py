"""The production WheelInstaller: `uv pip install --target` for this interpreter."""

import subprocess
import sys
from pathlib import Path

from backend_logic.plugins.environment.contracts import EnvironmentBuildError


class UvWheelInstaller:
    """Runs uv as a child process. It reaches the package index, so tests use a fake."""

    def install(self, requirements: tuple[str, ...], target: Path) -> None:
        # Requirements come from trusted manifests, but an option-shaped string would change
        # what uv does rather than what it installs.
        options = [item for item in requirements if item.startswith("-")]
        if options:
            raise EnvironmentBuildError(f"plugin requirements cannot be options: {options}")
        command = [
            "uv",
            "pip",
            "install",
            "--target",
            str(target),
            "--python",
            sys.executable,
            *requirements,
        ]
        try:
            subprocess.run(command, check=True, stdin=subprocess.DEVNULL)
        except FileNotFoundError as error:
            raise EnvironmentBuildError(
                "uv is required to install plugin Python dependencies "
                f"({', '.join(requirements)}) and was not found on this system"
            ) from error
        except subprocess.CalledProcessError as error:
            raise EnvironmentBuildError(
                f"uv could not install {', '.join(requirements)} (exit status {error.returncode})"
            ) from None
