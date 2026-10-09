# MCP migration to DSH

Project-local definitions live in `mcp.json`. The `rt/plugins/project-mcp`
wrapper loads them into the exact Agent opened in this Git project, using the
native DSH MCP client. Relative `cwd` is resolved against this project root.
Opening a session here starts the declared commands; this is not a sandbox.

Legacy `.mcp.json` (Claude format, with its `directTools` flag) and
`.agents/mcp_config.json` were removed. The wrapper never read either, and the
latter was also incomplete — it never listed `alex-tavern-plugin-author`.

The Codex-only `startup_timeout_sec` and `default_tools_approval_mode` fields
have no native equivalent and were not invented; call timeouts were preserved.
