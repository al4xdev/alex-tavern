"""Per-plugin data space: storage directory, config JSON and journal events.

Plugin code reaches its space through `space.run(plugin_id)`; core pipelines never carry it
(plugins2.md principle 1). Boot configures the process-wide host once (`space.configure`)
before any plugin module is imported.
"""
