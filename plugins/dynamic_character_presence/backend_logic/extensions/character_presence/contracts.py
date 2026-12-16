from dataclasses import dataclass

from backend_logic.plugins.contracts import PluginId
from backend_logic.world.characters.contracts import ActorId

PLUGIN_ID = PluginId("dev.alex-tavern.dynamic-character-presence")
# The extra top-level property of the Director response (schema wrapper adds it, decode
# wrapper removes it before the strict core decoder).
FIELD = "presence_update"
SETTING = "allow_narrator_presence_changes"


@dataclass(frozen=True, repr=False)
class Roster:
    """Who the Director may move, as captured from one beat's admitted references.

    `present`/`absent` pair each internal id with its exact public (mind) name in cast
    order. Ids are program-only: only the names reach the prompt and the schema. Nothing
    here marks the controlled character; it is an ordinary entry of `present`.
    """

    present: tuple[tuple[ActorId, str], ...]
    absent: tuple[tuple[ActorId, str], ...]


@dataclass(frozen=True, repr=False)
class Unchanged:
    """The Director left `presence_update` null (or named nobody)."""


@dataclass(frozen=True, repr=False)
class Change:
    """An admitted shape: arrivals were absent, departures present, at prompt time.

    Still a proposal: the draft may refuse it (`apply`).
    """

    arrivals: tuple[ActorId, ...]
    departures: tuple[ActorId, ...]


@dataclass(frozen=True, repr=False)
class Rejected:
    """The proposal is discarded; the rest of the beat commits. `reason` is journal-only."""

    reason: str


type Proposal = Unchanged | Change | Rejected


@dataclass(frozen=True, repr=False)
class Applied:
    present: tuple[ActorId, ...]
    arrivals: tuple[ActorId, ...]
    departures: tuple[ActorId, ...]


type Outcome = Unchanged | Applied | Rejected
