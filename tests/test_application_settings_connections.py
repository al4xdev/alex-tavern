"""Application-settings run with finite typed fixtures, not a production config parser."""

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Literal, Self

import pytest

from backend_logic.runtime.config.application.container import Container
from backend_logic.runtime.config.application.contracts import (
    ApplicationSettings,
    AutoEventPolicy,
    AutonomousBeatLimit,
    CompactionPolicy,
    Field,
    Probability,
    RecentTurnCount,
    SettingsError,
    StoryDirection,
    ThresholdPercent,
)
from backend_logic.runtime.config.application.pipeline import Pipe
from backend_logic.runtime.config.application.run import run
from backend_logic.storage.files import JsonValue

type Case = Literal[
    "configured",
    "optional_defaults",
    "not_object",
    "wrong_schema",
    "bool_schema",
    "bad_probability",
    "bad_threshold",
    "bad_limit",
]
type Step = Literal[
    "object", "schema", "language", "compaction", "events", "autonomy", "direction", "output"
]


@dataclass
class Fixture:
    document: JsonValue
    expected: ApplicationSettings
    failed_field: Field | None
    calls: list[Step] = field(default_factory=list)


@dataclass
class Simulation(Container):
    fixture: Fixture | None = None


class SimulatedApplication(Pipe):
    def __init__(self) -> None:
        self.container: Simulation = Simulation()

    def require_object(self) -> Self:
        fixture = self.container.fixture
        if fixture is None or self.container.input != fixture.document:
            raise AssertionError("application run received a different external document")
        fixture.calls.append("object")
        if not isinstance(self.container.input, dict):
            raise SettingsError(None)
        self.container.document = deepcopy(self.container.input)
        return self

    def admit_schema(self, *, expected: Literal[2]) -> Self:
        if self.container.document is None or self.container.fixture is None:
            raise RuntimeError("schema requires completed object admission")
        self.container.fixture.calls.append("schema")
        if self.container.fixture.failed_field == "schema_version":
            raise SettingsError("schema_version")
        assert self.container.document["schema_version"] == expected
        self.container.schema_admitted = True
        return self

    def read_language(self, *, default: str, allow_empty: Literal[True]) -> Self:
        fixture = self.container.fixture
        if (
            fixture is None
            or self.container.document is None
            or self.container.schema_admitted is not True
        ):
            raise RuntimeError("language requires admitted current schema")
        fixture.calls.append("language")
        assert default == "" and allow_empty is True
        raw = self.container.document.get("language", default)
        if not isinstance(raw, str):
            raise AssertionError("finite fixture needs a string language")
        assert raw.strip() == fixture.expected.language
        self.container.language = fixture.expected.language
        return self

    def read_compaction(self, *, min_percent: Literal[1], max_percent: Literal[100]) -> Self:
        fixture = self.container.fixture
        if fixture is None or self.container.language is None:
            raise RuntimeError("compaction fixture requires preceding language admission")
        assert (min_percent, max_percent) == (1, 100)
        fixture.calls.append("compaction")
        if fixture.failed_field == "automatic_compaction_threshold_percent":
            raise SettingsError(fixture.failed_field)
        self.container.compaction = deepcopy(fixture.expected.compaction)
        return self

    def read_auto_events(
        self,
        *,
        default_enabled: bool,
        default_base: float,
        default_growth: float,
        default_max: float,
    ) -> Self:
        fixture = self.container.fixture
        if fixture is None or self.container.compaction is None:
            raise RuntimeError("auto-event fixture requires compaction slice")
        assert (default_enabled, default_base, default_growth, default_max) == (
            True,
            0.05,
            0.12,
            0.85,
        )
        fixture.calls.append("events")
        if fixture.failed_field == "auto_event_base_probability":
            raise SettingsError(fixture.failed_field)
        self.container.auto_events = deepcopy(fixture.expected.auto_events)
        return self

    def read_autonomy(
        self, *, default_limit: Literal[6], min_limit: Literal[1], max_limit: Literal[24]
    ) -> Self:
        fixture = self.container.fixture
        if fixture is None or self.container.auto_events is None:
            raise RuntimeError("autonomy fixture requires preceding event slice")
        assert (default_limit, min_limit, max_limit) == (6, 1, 24)
        fixture.calls.append("autonomy")
        if fixture.failed_field == "autonomous_burst_max_beats":
            raise SettingsError(fixture.failed_field)
        self.container.autonomous_limit = fixture.expected.autonomous_burst_max_beats
        return self

    def read_direction(self, *, default_roteiro: bool, default_alignment: bool) -> Self:
        fixture = self.container.fixture
        if fixture is None or self.container.autonomous_limit is None:
            raise RuntimeError("direction fixture requires admitted beat limit")
        assert (default_roteiro, default_alignment) == (False, False)
        fixture.calls.append("direction")
        self.container.direction = deepcopy(fixture.expected.direction)
        return self

    def materialize(self) -> ApplicationSettings:
        if (
            self.container.language is None
            or self.container.compaction is None
            or self.container.auto_events is None
        ):
            raise RuntimeError("output requires language/compaction/events")
        if (
            self.container.direction is None
            or self.container.autonomous_limit is None
            or self.container.fixture is None
        ):
            raise RuntimeError("output requires direction/autonomy")
        self.container.fixture.calls.append("output")
        return ApplicationSettings(
            self.container.language,
            self.container.compaction,
            self.container.auto_events,
            self.container.autonomous_limit,
            self.container.direction,
        )


def prepare(case: Case) -> Fixture:
    defaults = case == "optional_defaults"
    expected = ApplicationSettings(
        "" if defaults else "English",
        CompactionPolicy(
            RecentTurnCount(9 if defaults else 310),
            not defaults,
            ThresholdPercent(100 if defaults else 77),
        ),
        AutoEventPolicy(True, Probability(0.05), Probability(0.12), Probability(0.85))
        if defaults
        else AutoEventPolicy(False, Probability(0.9), Probability(0.3), Probability(0.4)),
        AutonomousBeatLimit(6 if defaults else 24),
        StoryDirection(False, not defaults),
    )
    document: dict[str, JsonValue] = {
        "schema_version": 2,
        "compaction_keep_recent_turns": expected.compaction.keep_recent_turns,
        "automatic_compaction_enabled": expected.compaction.automatic_enabled,
        "automatic_compaction_threshold_percent": expected.compaction.threshold_percent,
        # Outside this child's authority: the parent still has to admit provider membership/config.
        "active_provider": "fixture-provider",
        "providers": {},
    }
    if not defaults:
        document.update(
            {
                "language": " English ",
                "auto_event_enabled": False,
                "auto_event_base_probability": 0.9,
                "auto_event_growth_per_quiet_turn": 0.3,
                "auto_event_max_probability": 0.4,
                "autonomous_burst_max_beats": 24,
                "roteiro_enabled": False,
                "character_roteiro_alignment_enabled": True,
            }
        )
    invalid: Field | None = None
    if case == "not_object":
        return Fixture(["not", "an", "object"], expected, None)
    if case in {"wrong_schema", "bool_schema"}:
        document["schema_version"] = 1 if case == "wrong_schema" else True
        invalid = "schema_version"
    elif case == "bad_probability":
        document["auto_event_base_probability"] = 2.0
        invalid = "auto_event_base_probability"
    elif case == "bad_threshold":
        document["automatic_compaction_threshold_percent"] = 0
        invalid = "automatic_compaction_threshold_percent"
    elif case == "bad_limit":
        document["autonomous_burst_max_beats"] = 25
        invalid = "autonomous_burst_max_beats"
    return Fixture(document, expected, invalid)


@pytest.mark.parametrize(
    "case",
    [
        "configured",
        "optional_defaults",
        "not_object",
        "wrong_schema",
        "bool_schema",
        "bad_probability",
        "bad_threshold",
        "bad_limit",
    ],
)
def test_actual_application_settings_sequence_preserves_slice_and_admission_boundaries(
    case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = prepare(case)
    before = deepcopy(fixture.document)
    pipe = SimulatedApplication()
    pipe.container.fixture = fixture

    def factory(initial: JsonValue) -> Pipe:
        pipe.container.input = initial
        return pipe

    monkeypatch.setattr(Pipe, "get", staticmethod(factory))
    if case in {"configured", "optional_defaults"}:
        actual = run(fixture.document)
        assert actual == fixture.expected
        assert actual.compaction is not fixture.expected.compaction
        assert fixture.calls == [
            "object",
            "schema",
            "language",
            "compaction",
            "events",
            "autonomy",
            "direction",
            "output",
        ]
        if case == "configured":
            assert actual.auto_events.base_probability > actual.auto_events.max_probability
            assert (
                not actual.direction.roteiro_enabled
                and actual.direction.character_alignment_enabled
            )
        else:
            assert actual.language == ""
    else:
        with pytest.raises(SettingsError) as error:
            run(fixture.document)
        assert error.value.field == fixture.failed_field
        assert "output" not in fixture.calls
        expected_last: Step = (
            "object"
            if case == "not_object"
            else "schema"
            if case in {"wrong_schema", "bool_schema"}
            else "compaction"
            if case == "bad_threshold"
            else "events"
            if case == "bad_probability"
            else "autonomy"
        )
        assert fixture.calls[-1] == expected_last
    assert fixture.document == before
