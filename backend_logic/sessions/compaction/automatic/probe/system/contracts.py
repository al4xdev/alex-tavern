from dataclasses import dataclass

from ..capture.contracts import CapturedProbe


@dataclass(frozen=True, repr=False)
class SystemProbe:
    """Private captures plus system text only; not complete messages or Probe.build."""

    captured: CapturedProbe
    system: str
