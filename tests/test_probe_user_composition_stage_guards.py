"""Parent-owned composition guards, separate from delegated leaf semantics."""

from typing import Literal

import pytest

from backend_logic.roles.director.prompts.user.prepare.pipeline import Pipe as PreparationPipe
from backend_logic.roles.director.references.history.validate.pipeline import Pipe as HistoryPipe
from backend_logic.sessions.compaction.automatic.probe.user.prepare.pipeline import (
    Pipe as ProbePipe,
)

type Stage = Literal[
    "role-refs", "role-history", "role-window", "upper-system", "upper-user", "history-records"
]


@pytest.mark.parametrize(
    "stage",
    (
        "role-refs",
        "role-history",
        "role-window",
        "upper-system",
        "upper-user",
        "history-records",
    ),
)
def test_composition_stages_reject_missing_input(stage: Stage) -> None:
    with pytest.raises(RuntimeError):
        if stage == "role-refs":
            PreparationPipe().capture_references()
        elif stage == "role-history":
            PreparationPipe().validate_history()
        elif stage == "role-window":
            PreparationPipe().capture_window()
        elif stage == "upper-system":
            ProbePipe().render_system()
        elif stage == "upper-user":
            ProbePipe().prepare_user()
        else:
            HistoryPipe().validate_records()
