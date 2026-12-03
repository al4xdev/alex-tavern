"""One immutable vocabulary authority for receipt legality and physical conditions.

Source durable_state20–80. These are shared schema rules, not runtime configuration
or independently loaded state. Current provenance/authority still need admission.
"""

from types import MappingProxyType

from .contracts import PhysicalDimension, PhysicalKind, PhysicalState

STATES = MappingProxyType[PhysicalDimension, frozenset[PhysicalState]](
    {
        "vitality": frozenset({"active", "incapacitated", "dead"}),
        "aperture": frozenset({"closed", "ajar", "open"}),
        "security": frozenset({"unlocked", "locked", "sealed"}),
        "integrity": frozenset({"intact", "damaged", "destroyed"}),
        "traversability": frozenset({"clear", "obstructed"}),
        "resource": frozenset({"ready", "spent"}),
    }
)
DIMENSIONS = MappingProxyType[PhysicalKind, frozenset[PhysicalDimension]](
    {
        "actor": frozenset({"vitality"}),
        "passage": frozenset({"aperture", "security", "integrity", "traversability"}),
        "container": frozenset({"aperture", "security", "integrity"}),
        "object": frozenset({"integrity", "resource"}),
        "structure": frozenset({"integrity"}),
    }
)
TRANSITIONS = MappingProxyType[PhysicalDimension, frozenset[tuple[PhysicalState, PhysicalState]]](
    {
        "vitality": frozenset(
            {
                ("active", "incapacitated"),
                ("active", "dead"),
                ("incapacitated", "active"),
                ("incapacitated", "dead"),
            }
        ),
        "aperture": frozenset(
            {
                ("closed", "ajar"),
                ("closed", "open"),
                ("ajar", "closed"),
                ("ajar", "open"),
                ("open", "ajar"),
                ("open", "closed"),
            }
        ),
        "security": frozenset(
            {
                ("unlocked", "locked"),
                ("unlocked", "sealed"),
                ("locked", "unlocked"),
                ("locked", "sealed"),
                ("sealed", "unlocked"),
                ("sealed", "locked"),
            }
        ),
        "integrity": frozenset(
            {
                ("intact", "damaged"),
                ("intact", "destroyed"),
                ("damaged", "destroyed"),
            }
        ),
        "traversability": frozenset({("clear", "obstructed"), ("obstructed", "clear")}),
        "resource": frozenset({("ready", "spent")}),
    }
)
