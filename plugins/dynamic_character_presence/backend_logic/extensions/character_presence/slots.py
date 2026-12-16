"""Per-operation handoffs between this plugin's wrappers of one Director beat.

Order inside a turn operation, per beat: context clears `proposal` and sets (or clears)
`roster`; schema reads `roster`; decode reads it and sets `proposal`; moods (only for an
accepted beat) takes `proposal`. A beat rolled back as empty never reaches moods, and the
next beat's context clears its proposal, so a stale proposal cannot reach a later beat.
"""

from backend_logic.extensions.scope import Slot

from .contracts import Proposal, Roster

roster: Slot[Roster] = Slot("dev.alex-tavern.dynamic-character-presence.roster")
proposal: Slot[Proposal] = Slot("dev.alex-tavern.dynamic-character-presence.proposal")
