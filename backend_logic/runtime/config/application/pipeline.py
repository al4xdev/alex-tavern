from copy import deepcopy
from typing import Literal, Self

from backend_logic.storage.files import JsonValue

from .container import Container
from .contracts import (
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


def _boolean(value: JsonValue, field: Field) -> bool:
    if not isinstance(value, bool):
        raise SettingsError(field, f"{field} must be a boolean")
    return value


def _probability(value: JsonValue, field: Field) -> Probability:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.0 <= value <= 1.0:
        raise SettingsError(field, f"{field} must be a number between 0 and 1")
    return Probability(float(value))


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: JsonValue) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def require_object(self) -> Self:
        """Require external JSON object; keep a detached ingress document, not a domain bag."""
        if not isinstance(self.container.input, dict):
            raise SettingsError(None)
        self.container.document = deepcopy(self.container.input)
        return self

    def admit_schema(self, *, expected: Literal[2]) -> Self:
        """Require document; reject missing/bool/noninteger/other schema, no migration/default.

        Success sets schema_admitted only. This does not validate the provider section.
        """
        if self.container.document is None:
            raise RuntimeError("schema requires completed object admission")
        value = self.container.document.get("schema_version")
        if isinstance(value, bool) or not isinstance(value, int) or value != expected:
            raise SettingsError(
                "schema_version", f"schema_version must be {expected}, got {value!r}"
            )
        self.container.schema_admitted = True
        return self

    def _admitted_document(self) -> dict[str, JsonValue]:
        if self.container.document is None or self.container.schema_admitted is not True:
            raise RuntimeError("application settings require admitted current schema")
        return self.container.document

    def read_language(self, *, default: str, allow_empty: Literal[True]) -> Self:
        """Require schema admission; current language defaults empty, must be str, then strip.

        Empty configured language is meaningful; never invent a Portuguese fallback here.
        """
        value = self._admitted_document().get("language", default)
        if not isinstance(value, str) or (not allow_empty and not value.strip()):
            raise SettingsError("language", "language must be a string")
        self.container.language = value.strip()
        return self

    def read_compaction(self, *, min_percent: Literal[1], max_percent: Literal[100]) -> Self:
        """Require schema admission; three compaction fields are REQUIRED, with no defaults.

        keep_recent_turns is positive int, not bool; enabled is bool; threshold is
        integer within the given bounds, not bool. No conversion of fractional ratios.
        """
        document = self._admitted_document()
        keep = document.get("compaction_keep_recent_turns")
        if isinstance(keep, bool) or not isinstance(keep, int) or keep <= 0:
            raise SettingsError(
                "compaction_keep_recent_turns",
                "compaction_keep_recent_turns must be a positive integer",
            )
        enabled = _boolean(
            document.get("automatic_compaction_enabled"), "automatic_compaction_enabled"
        )
        threshold = document.get("automatic_compaction_threshold_percent")
        if (
            isinstance(threshold, bool)
            or not isinstance(threshold, int)
            or not min_percent <= threshold <= max_percent
        ):
            raise SettingsError(
                "automatic_compaction_threshold_percent",
                "automatic_compaction_threshold_percent must be an integer from "
                f"{min_percent} to {max_percent}",
            )
        self.container.compaction = CompactionPolicy(
            RecentTurnCount(keep), enabled, ThresholdPercent(threshold)
        )
        return self

    def read_auto_events(
        self,
        *,
        default_enabled: bool,
        default_base: float,
        default_growth: float,
        default_max: float,
    ) -> Self:
        """Require schema admission; admit current-schema optional auto-event fields.

        Enabled must be bool. Each probability is numeric, not bool, within [0,1].
        These are declared optional schema2 fields, not fallback for old schemas.
        Source imposes no base<=max relationship; do not invent one or clamp values.
        """
        document = self._admitted_document()
        self.container.auto_events = AutoEventPolicy(
            _boolean(document.get("auto_event_enabled", default_enabled), "auto_event_enabled"),
            _probability(
                document.get("auto_event_base_probability", default_base),
                "auto_event_base_probability",
            ),
            _probability(
                document.get("auto_event_growth_per_quiet_turn", default_growth),
                "auto_event_growth_per_quiet_turn",
            ),
            _probability(
                document.get("auto_event_max_probability", default_max),
                "auto_event_max_probability",
            ),
        )
        return self

    def read_autonomy(
        self, *, default_limit: Literal[6], min_limit: Literal[1], max_limit: Literal[24]
    ) -> Self:
        """Require schema admission; current optional beat limit must be bounded int, not bool."""
        value = self._admitted_document().get("autonomous_burst_max_beats", default_limit)
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not min_limit <= value <= max_limit
        ):
            raise SettingsError(
                "autonomous_burst_max_beats",
                f"autonomous_burst_max_beats must be an integer from {min_limit} to {max_limit}",
            )
        self.container.autonomous_limit = AutonomousBeatLimit(value)
        return self

    def read_direction(self, *, default_roteiro: bool, default_alignment: bool) -> Self:
        """Require schema admission; optional direction flags must be bool, preserved separately.

        Alignment is only effective with roteiro enabled. Do not silently rewrite its
        stored setting when roteiro is off; role projection decides whether to use it.
        """
        document = self._admitted_document()
        self.container.direction = StoryDirection(
            _boolean(document.get("roteiro_enabled", default_roteiro), "roteiro_enabled"),
            _boolean(
                document.get("character_roteiro_alignment_enabled", default_alignment),
                "character_roteiro_alignment_enabled",
            ),
        )
        return self

    def materialize(self) -> ApplicationSettings:
        """Require all typed slices, preserving language empty vs unset; no file I/O/secrets."""
        self._admitted_document()
        if (
            self.container.language is None
            or self.container.compaction is None
            or self.container.auto_events is None
            or self.container.autonomous_limit is None
            or self.container.direction is None
        ):
            raise RuntimeError("application output requires every admitted settings slice")
        return ApplicationSettings(
            self.container.language,
            self.container.compaction,
            self.container.auto_events,
            self.container.autonomous_limit,
            self.container.direction,
        )
