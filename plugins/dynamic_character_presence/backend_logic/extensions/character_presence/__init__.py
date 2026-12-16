"""Dynamic Character Presence (`dev.alex-tavern.dynamic-character-presence`).

Presence itself is core state (`Scene.present_characters`); the human edits it through the
core presence routes (this plugin's frontend panel calls them). This package adds the
optional Director path, carried across four wrappers of one beat (`slots`):

    roles.director.beat.context  -> capture.run (roster) + describe.run (PRESENCE line)
    roles.director.beat.schema   -> schema.run (`presence_update`, public names only)
    roles.director.beat.decode   -> read.run (pops the field before the strict decoder)
    sessions.turn.moods          -> apply.run (admits it on the accepted beat's draft)

Only exact public names reach the Director; internal ids stay program-only and no actor is
singled out. Refusals are journaled, never told to the model, and never fail the beat.
"""
