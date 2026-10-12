"""Machine-readable extension points exported to docs, tooling, and agent MCPs."""

from __future__ import annotations

from typing import Any

HOOK_CONTRACTS: dict[str, dict[str, Any]] = {
    "session.start": {
        "kind": "filter",
        "value": "session config dict",
        "context": ["runner"],
        "commit": "before",
        "description": "Rewrite complete session creation input before defaults are resolved.",
    },
    "session.before_commit": {
        "kind": "filter",
        "value": "GameState",
        "context": ["kind", "runner"],
        "commit": "before",
        "description": "Mutate a new session draft immediately before its first save.",
    },
    "session.after_commit": {
        "kind": "action",
        "value": "context only",
        "context": ["game", "kind"],
        "commit": "after",
        "description": "Observe a newly durable session.",
    },
    "narrator.call": {
        "kind": "wrapper",
        "value": "async Narrator operation",
        "context": ["game", "turn_number", "runner"],
        "commit": "before",
        "description": "Replace, surround, or bypass the complete Narrator call.",
    },
    "narrator.context": {
        "kind": "filter",
        "value": "list[str] of extra prompt lines",
        "context": ["game", "turn_number", "runner"],
        "commit": "before",
        "description": "Append read-only context lines to the Narrator's user prompt.",
    },
    "narrator.schema": {
        "kind": "filter",
        "value": "{'properties': dict, 'required': list[str]}",
        "context": ["game", "turn_number", "runner"],
        "commit": "before",
        "description": (
            "Extend the Narrator's JSON schema with an optional, plugin-owned property. "
            "Provider-independent — the property's own JSON Schema carries its semantics "
            "(e.g. a 'description'); pair it with narrator.context for prose guidance."
        ),
    },
    "narrator.result": {
        "kind": "filter",
        "value": "GameState (same-turn draft)",
        "context": ["narrator_output", "turn_number", "runner"],
        "commit": "before",
        "description": (
            "Validate and apply one plugin's own narrator.schema property to the turn draft. "
            "A plugin that finds its proposal invalid must return the draft unchanged (and may "
            "journal why) instead of raising — raising trips the shared crash policy and disables "
            "the plugin, which is reserved for genuine bugs, not routine LLM validation failures."
        ),
    },
    "character.call": {
        "kind": "wrapper",
        "value": "async Character operation",
        "context": ["game", "character_id", "turn_number", "runner"],
        "commit": "before",
        "description": "Replace, surround, or bypass the complete Character call.",
    },
    "engine.input": {
        "kind": "filter",
        "value": "EngineInput",
        "context": ["game", "turn_number", "runner", "operation_id"],
        "commit": "before",
        "description": (
            "Transform speech, thought, action and event; preserve routing and audience. "
            "Required, retryable: failure aborts input without disabling the filter."
        ),
    },
    "engine.output": {
        "kind": "filter",
        "value": "EngineOutput (operation, viewer_id, texts)",
        "context": ["game", "turn_number", "runner", "operation_id"],
        "commit": "none",
        "description": (
            "Transform selected reader texts after visibility projection; preserve keys and "
            "wire structure. Failure retains the canonical result for presentation retry "
            "and does not disable the filter."
        ),
    },
    "narrator.output": {
        "kind": "filter",
        "value": "Narrator output dict",
        "context": ["game", "turn_number", "runner"],
        "commit": "before",
        "description": "Inspect or replace narration, routing, scene, and mood updates.",
    },
    "character.output": {
        "kind": "filter",
        "value": "CharacterOutput",
        "context": ["game", "character_id", "turn_number", "runner"],
        "commit": "before",
        "description": "Inspect or replace character speech and private thought.",
    },
    "turn.before_commit": {
        "kind": "filter",
        "value": "GameState",
        "context": ["kind", "runner"],
        "commit": "before",
        "description": "Last transactional mutation point; failed drafts are discarded.",
    },
    "turn.after_commit": {
        "kind": "action",
        "value": "context only",
        "context": ["game", "kind"],
        "commit": "after",
        "description": "Post-commit side effects; failures never replay the committed turn.",
    },
    "suggestions.output": {
        "kind": "filter",
        "value": "suggestion list",
        "context": ["game", "target_id", "runner"],
        "commit": "none",
        "description": "Inspect or replace move suggestions.",
    },
    "undo.before_commit": {
        "kind": "filter",
        "value": "GameState",
        "context": ["turn_number", "removed", "runner"],
        "commit": "before",
        "description": "Mutate the isolated state produced by undo before save.",
    },
    "undo.after_commit": {
        "kind": "action",
        "value": "context only",
        "context": ["game", "turn_number", "removed"],
        "commit": "after",
        "description": "Observe a durable undo.",
    },
    "compaction.before_commit": {
        "kind": "filter",
        "value": "CompactionDraft",
        "context": ["cutoff", "evicted", "runner"],
        "commit": "before",
        "description": "Mutate reversible history, summaries, notes, or plugin state.",
    },
    "compaction.after_commit": {
        "kind": "action",
        "value": "context only",
        "context": ["game", "cutoff", "evicted"],
        "commit": "after",
        "description": "Observe a durable compaction.",
    },
    "compaction.restore_after_commit": {
        "kind": "action",
        "value": "context only",
        "context": ["game", "result"],
        "commit": "after",
        "description": "Observe a successfully restored compaction backup.",
    },
    "compaction.undo_conflict": {
        "kind": "filter",
        "value": "plugin-owned state namespace",
        "context": ["paths", "checkpoint_id", "runner"],
        "commit": "before",
        "description": "Resolve later writes to paths changed by an undone compaction.",
    },
}


class Hook:
    """Canonical hook names, so a typo in the core is an AttributeError.

    Plugins keep registering by string — this protects the side that DISPATCHES.
    ``tests/test_plugin_contract.py`` proves these, HOOK_CONTRACTS and the actual
    call sites stay one set.
    """

    SESSION_START = "session.start"
    SESSION_BEFORE_COMMIT = "session.before_commit"
    SESSION_AFTER_COMMIT = "session.after_commit"
    NARRATOR_CALL = "narrator.call"
    NARRATOR_CONTEXT = "narrator.context"
    NARRATOR_SCHEMA = "narrator.schema"
    NARRATOR_RESULT = "narrator.result"
    CHARACTER_CALL = "character.call"
    ENGINE_INPUT = "engine.input"
    ENGINE_OUTPUT = "engine.output"
    NARRATOR_OUTPUT = "narrator.output"
    CHARACTER_OUTPUT = "character.output"
    TURN_BEFORE_COMMIT = "turn.before_commit"
    TURN_AFTER_COMMIT = "turn.after_commit"
    SUGGESTIONS_OUTPUT = "suggestions.output"
    UNDO_BEFORE_COMMIT = "undo.before_commit"
    UNDO_AFTER_COMMIT = "undo.after_commit"
    COMPACTION_BEFORE_COMMIT = "compaction.before_commit"
    COMPACTION_AFTER_COMMIT = "compaction.after_commit"
    COMPACTION_RESTORE_AFTER_COMMIT = "compaction.restore_after_commit"
    COMPACTION_UNDO_CONFLICT = "compaction.undo_conflict"


CONTRIBUTION_SLOTS = {
    "providers": "LLM provider descriptors backed by a registered ProviderAdapter",
    "routes": "HTTP route descriptors or unsafe host mutations",
    "settings": "Plugin-owned configuration UI",
    "panels": "Game-view panel definitions",
}

PERMISSIONS = {
    "config.read": "Read the plugin-owned configuration object",
    "config.write": "Replace the plugin-owned configuration object",
    "storage.write": "Write files inside the plugin's private storage namespace",
    "network": "Perform outbound HTTP requests",
    "model.call": "Call the active provider through the structured core model gateway",
    "session.state.write": "Mutate GameState and namespaced plugin_state",
    "provider.replace": "Register or replace an LLM provider adapter",
    "unsafe": "Reach or replace arbitrary runtime objects",
    "frontend.dom.mount": "Mount UI into a named frontend slot",
    "frontend.provider.register": "Register a browser-side provider adapter",
    "frontend.action.register": "Register a browser-side slash action",
    "frontend.command-renderer.register": "Render a plugin-namespaced command result",
    "frontend.app.register": "Register an explicit app-drawer launcher",
}

SERVICES = {
    "model.call_json": {
        "kind": "async structured model call",
        "arguments": [
            "hook_context",
            "messages",
            "json_schema",
            "max_tokens",
            "use_configured_language",
        ],
        "requires_context": ["game", "turn_number", "runner"],
        "provider": "active provider through the shared client and ProviderAdapter",
        "agent": "plugin:<plugin_id>",
        "secrets": "never exposed to the plugin",
        "validation": "JSON Schema plus local validation and shared retries",
    },
    "storage": {
        "kind": "private path-safe filesystem namespace",
        "access": "context.storage",
        "root": ".data/plugins/storage/<plugin-id>/",
        "api": [
            "path",
            "resolve(*parts)",
            "open(*parts, mode)",
            "exists",
            "mkdir",
            "remove(*parts, recursive)",
            "for_session(session_id)",
        ],
        "safety": "rejects absolute paths, .. traversal, symlink escape; contents opaque to core",
        "vs_config": "config is small/validated JSON; storage is arbitrary plugin-owned files",
        "docs": "docs/plugin-storage.md",
    },
}

SETTINGS = {
    "registration": "context.contribute('settings', descriptor)",
    "storage": "context.config.read()/.write() — one JSON object per plugin",
    "descriptor": {
        "required": ["fields"],
        "field": {
            "required": ["key", "type", "label", "default"],
            "types": ["boolean"],
            "locales": ["en", "pt-BR"],
        },
    },
    "defaults": "Materialized into the plugin's stored config the first time it activates.",
    "renderer": "Generic — the frontend renders any declared descriptor; no per-plugin branch.",
}

COMMANDS = {
    "registration": "context.command(descriptor, handler)",
    "schema_version": 2,
    "scope": (
        "session-bound utility; receives an isolated GameState and cannot mutate narrative state"
    ),
    "descriptor": {
        "required": [
            "name",
            "title",
            "summary",
            "icon",
            "aliases",
            "keywords",
            "inputs",
            "result_kind",
        ],
        "locales": ["en", "pt-BR"],
        "input_types": ["text", "textarea", "file"],
        "result_namespaces": ["core/*", "<plugin-id>/*"],
    },
    "handler": {
        "arguments": ["normalized_payload", "command_context"],
        "payload": {"values": "text and textarea inputs", "files": "decoded file inputs"},
        "context": ["game", "turn_number", "runner", "operation_id"],
        "result": "JSON object",
    },
}

FRONTEND_SLASH = {
    "actions": {
        "registration": "sdk.registerAction(descriptor, handler)",
        "descriptor": {
            "required": [
                "name",
                "title",
                "summary",
                "icon",
                "aliases",
                "keywords",
                "scope",
            ],
            "locales": ["en", "pt-BR"],
            "scopes": ["global", "session"],
        },
        "availability": "session actions require an open, idle session",
        "namespace": "names and aliases are shared with core actions and backend tools",
    },
    "command_result_renderers": {
        "registration": "sdk.registerCommandResultRenderer(kind, renderer)",
        "namespace": "kind must start with <plugin-id>/; core/* is reserved",
        "availability": "a backend tool without a renderer is disabled before execution",
    },
}

FRONTEND_APPS = {
    "registration": "sdk.registerAppEntry(descriptor, handler)",
    "descriptor": {
        "required": ["name", "title", "icon"],
        "additional_properties": False,
        "name": "plugin-local kebab-case; internal identity is <plugin-id>/<name>",
        "title": {"required_locales": ["en", "pt-BR"], "rendering": "textContent"},
        "icon": {"type": "non-empty text", "max_length": 32, "rendering": "textContent"},
    },
    "ordering": "seven core entries first, then deterministic plugin activation/registration order",
    "cleanup": "all entries from a frontend activation are removed if activation fails",
    "scope": "launcher only; no router, iframe, or general application host",
}


def exported_contract() -> dict[str, Any]:
    from src.models import SESSION_SCHEMA_VERSION

    return {
        "schema_version": 2,
        "lifecycle": {
            "router": (
                "context.register_router(APIRouter): local routes mounted at /plugins/<plugin_id>"
            ),
            "shutdown": (
                "context.on_shutdown(async callback): reverse order, including setup failure"
            ),
            "frontend_request": (
                "sdk.request(local_path, options): apiFetch, no-store, no external URLs or query"
            ),
            "boot": (
                "Experience bootstrap, plugin adapters, persisted config validation, router mount"
            ),
        },
        # Which core produced this contract, so the hub can refuse a scaffold
        # generated against a different one instead of shipping a plugin that
        # registers hooks this build does not fire.
        "core_version": {
            "session_schema": SESSION_SCHEMA_VERSION,
            "hooks": len(HOOK_CONTRACTS),
        },
        "hooks": HOOK_CONTRACTS,
        "contribution_slots": CONTRIBUTION_SLOTS,
        "services": SERVICES,
        "settings": SETTINGS,
        "commands": COMMANDS,
        "frontend_slash": FRONTEND_SLASH,
        "frontend_apps": FRONTEND_APPS,
        "permissions": PERMISSIONS,
        "crash_policy": {
            "before_commit": "discard plugin draft, disable plugin for boot, continue clean",
            "after_commit": "record and disable plugin; never retry committed work",
            "engine_boundaries": (
                "abort required transformation; retain filter for retry; "
                "never replay committed work"
            ),
        },
    }
