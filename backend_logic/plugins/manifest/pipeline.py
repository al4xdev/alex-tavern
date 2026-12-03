import re
from typing import Literal, Self

from backend_logic.plugins.contracts import PluginId

from .container import Container, Stage
from .contracts import (
    ALLOWED_HOOKS,
    ALLOWED_PERMISSIONS,
    HookName,
    Input,
    ManifestError,
    Permission,
    PluginManifest,
    SemVer,
)

_SEMVER_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
_PLUGIN_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")

_ALLOWED_FIELDS = frozenset(
    {
        "plugin_id",
        "name",
        "version",
        "api_version",
        "sha256",
        "entrypoint",
        "dependencies",
        "permissions",
        "hooks",
        "providers",
    }
)
_REQUIRED_FIELDS = ("plugin_id", "name", "version", "api_version", "sha256")


def parse_semver(raw: str) -> SemVer:
    match = _SEMVER_RE.fullmatch(raw)
    if match is None:
        raise ManifestError("invalid_version")
    major, minor, patch = match.groups()
    return SemVer(major=int(major), minor=int(minor), patch=int(patch))


def _parse_permission(value: str) -> Permission:
    if value in ALLOWED_PERMISSIONS:
        match value:
            case (
                "state:read"
                | "state:write"
                | "model:call"
                | "provider:register"
                | "hooks:input"
                | "hooks:output"
                | "hooks:turn"
            ):
                return value
    raise ManifestError("invalid_permissions")


def _parse_hook(value: str) -> HookName:
    if value in ALLOWED_HOOKS:
        match value:
            case (
                "engine.input"
                | "engine.output"
                | "narrator.context"
                | "narrator.schema"
                | "narrator.call"
                | "narrator.output"
                | "narrator.result"
                | "character.call"
                | "character.output"
                | "suggestions.output"
                | "turn.before_commit"
                | "turn.after_commit"
                | "undo.before_commit"
                | "undo.after_commit"
                | "compaction.before_commit"
                | "compaction.after_commit"
            ):
                return value
    raise ManifestError("invalid_hooks")


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Plugin manifest pipeline requires stage {stage}")

    def admit(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Plugin manifest pipeline requires input")

        doc = initial.document
        if not isinstance(doc, dict):
            raise ManifestError("invalid_manifest")

        for key in doc:
            if key not in _ALLOWED_FIELDS:
                raise ManifestError("unknown_field")

        for field in _REQUIRED_FIELDS:
            if field not in doc:
                raise ManifestError("missing_field")

        raw_plugin_id = doc["plugin_id"]
        if not isinstance(raw_plugin_id, str) or _PLUGIN_ID_RE.fullmatch(raw_plugin_id) is None:
            raise ManifestError("invalid_plugin_id")
        plugin_id = PluginId(raw_plugin_id)

        raw_name = doc["name"]
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ManifestError("invalid_name")

        raw_version = doc["version"]
        if not isinstance(raw_version, str):
            raise ManifestError("invalid_version")
        version = parse_semver(raw_version)

        raw_api_version = doc["api_version"]
        if type(raw_api_version) is not int or raw_api_version != 2:
            raise ManifestError("unsupported_api_version")
        api_version: Literal[2] = 2

        raw_sha256 = doc["sha256"]
        if not isinstance(raw_sha256, str) or _SHA256_RE.fullmatch(raw_sha256) is None:
            raise ManifestError("invalid_sha256")

        raw_entrypoint = doc.get("entrypoint")
        if raw_entrypoint is not None and (
            not isinstance(raw_entrypoint, str) or not raw_entrypoint.strip()
        ):
            raise ManifestError("invalid_entrypoint")
        entrypoint: str | None = raw_entrypoint

        raw_dependencies = doc.get("dependencies", {})
        if not isinstance(raw_dependencies, dict):
            raise ManifestError("invalid_dependencies")
        dependencies: dict[PluginId, str] = {}
        for dep_id, constraint in raw_dependencies.items():
            if (
                not isinstance(dep_id, str)
                or _PLUGIN_ID_RE.fullmatch(dep_id) is None
                or dep_id == raw_plugin_id
                or not isinstance(constraint, str)
                or not constraint.strip()
            ):
                raise ManifestError("invalid_dependencies")
            dependencies[PluginId(dep_id)] = constraint

        raw_permissions = doc.get("permissions", [])
        if not isinstance(raw_permissions, list):
            raise ManifestError("invalid_permissions")
        permissions: list[Permission] = []
        seen_permissions: set[Permission] = set()
        for item in raw_permissions:
            if not isinstance(item, str):
                raise ManifestError("invalid_permissions")
            perm = _parse_permission(item)
            if perm in seen_permissions:
                raise ManifestError("invalid_permissions")
            seen_permissions.add(perm)
            permissions.append(perm)

        raw_hooks = doc.get("hooks", [])
        if not isinstance(raw_hooks, list):
            raise ManifestError("invalid_hooks")
        hooks: list[HookName] = []
        seen_hooks: set[HookName] = set()
        for item in raw_hooks:
            if not isinstance(item, str):
                raise ManifestError("invalid_hooks")
            hook = _parse_hook(item)
            if hook in seen_hooks:
                raise ManifestError("invalid_hooks")
            seen_hooks.add(hook)
            hooks.append(hook)

        raw_providers = doc.get("providers", [])
        if not isinstance(raw_providers, list):
            raise ManifestError("invalid_providers")
        providers: list[str] = []
        seen_providers: set[str] = set()
        for item in raw_providers:
            if not isinstance(item, str) or not item.strip() or item in seen_providers:
                raise ManifestError("invalid_providers")
            seen_providers.add(item)
            providers.append(item)

        self.container.manifest = PluginManifest(
            plugin_id=plugin_id,
            name=raw_name,
            version=version,
            api_version=api_version,
            sha256=raw_sha256,
            entrypoint=entrypoint,
            dependencies=dependencies,
            permissions=tuple(permissions),
            hooks=tuple(hooks),
            providers=tuple(providers),
        )
        self.container.stage = "admitted"
        return self

    def materialize(self) -> PluginManifest:
        self._require("admitted")
        if self.container.manifest is None:
            raise RuntimeError("Plugin manifest has not completed admission")
        return self.container.manifest
