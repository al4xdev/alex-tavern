"""Grammar-only cleanup of submitted text (`dev.alex-tavern.grammar-tools`).

`correct.run` is what this plugin's input wrapper applies: speech, thought and action are
sent together in one structured model call through `dev.alex-tavern.model`; `event` is
never touched. No other plugin is expected to import this package.
"""
