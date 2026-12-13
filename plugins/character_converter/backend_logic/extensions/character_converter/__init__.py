"""`/convert-character` (`dev.alex-tavern.character-converter`), plugin-owned code.

The command is contributed through the `backend_logic.commands.registry` seam (this plugin's
`wrap.py`); `convert.run` is its handler. It turns pasted text or one open Character Card
V1/V2/V3 (JSON, or PNG with a `ccv3`/`chara` tEXt chunk) into a native preset draft that the
core frontend opens for review (`core/character-preset-draft`); nothing is saved here.
"""
