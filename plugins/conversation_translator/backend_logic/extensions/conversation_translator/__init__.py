"""Portuguese/English translation at the conversation boundaries
(`dev.alex-tavern.conversation-translator`).

Input wrapper: the submitted speech, thought, action and event go from Portuguese to
English before the engine sees them. Presentation wrappers: every text the core already
selected for the viewer's projection goes from English to Portuguese. Translations are
cached per session in this plugin's storage, keyed by the projection's viewer, and model
calls go through `dev.alex-tavern.model`. No other plugin is expected to import this package.
"""
