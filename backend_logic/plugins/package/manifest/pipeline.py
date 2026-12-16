import keyword
import re
from pathlib import PurePosixPath
from typing import Self

from backend_logic.plugins.contracts import PluginId, parse_plugin_id
from backend_logic.plugins.package.contracts import (
    AddInjection,
    BooleanSetting,
    FrontendEntry,
    Injection,
    ModuleName,
    Namespace,
    OnError,
    OrderHints,
    OverrideInjection,
    PackageError,
    Permission,
    PluginManifest,
    Requirement,
    SettingLabel,
    WrapInjection,
)
from backend_logic.plugins.package.version import SemVer, VersionConstraint, VersionError
from backend_logic.storage.files import JsonValue

from .container import Container

_NAMESPACE = re.compile(r"^[a-z][a-z0-9_]*$")
_SETTING_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")

_PERMISSIONS: dict[str, Permission] = {
    "model.call": "model.call",
    "network": "network",
    "storage.write": "storage.write",
    "config.read": "config.read",
    "config.write": "config.write",
    "session.state.write": "session.state.write",
    "provider.register": "provider.register",
    "routes": "routes",
    "commands": "commands",
    "frontend.dom.mount": "frontend.dom.mount",
    "frontend.provider.register": "frontend.provider.register",
    "frontend.action.register": "frontend.action.register",
    "frontend.command-renderer.register": "frontend.command-renderer.register",
    "frontend.app.register": "frontend.app.register",
    "unsafe": "unsafe",
}
_ON_ERROR: dict[str, OnError] = {"abort": "abort", "fallback": "fallback"}


def _reject(path: str, reason: str) -> PackageError:
    return PackageError(f"plugin.json {path}: {reason}")


def _object(
    value: JsonValue, path: str, *, required: set[str], optional: set[str]
) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise _reject(path, "must be an object")
    unknown = sorted(set(value) - required - optional)
    if unknown:
        raise _reject(path, f"unknown keys {unknown}")
    missing = sorted(required - set(value))
    if missing:
        raise _reject(path, f"missing keys {missing}")
    return value


def _string(value: JsonValue, path: str, *, nonempty: bool) -> str:
    if not isinstance(value, str):
        raise _reject(path, "must be a string")
    if nonempty and not value.strip():
        raise _reject(path, "must be a non-empty string")
    return value


def _array(value: JsonValue, path: str) -> list[JsonValue]:
    if not isinstance(value, list):
        raise _reject(path, "must be an array")
    return value


def _plugin_id(value: JsonValue, path: str) -> PluginId:
    text = _string(value, path, nonempty=True)
    plugin_id = parse_plugin_id(text)
    if plugin_id is None:
        raise _reject(path, f"invalid plugin id {text!r}")
    return plugin_id


def _plugin_ids(value: JsonValue, path: str) -> tuple[PluginId, ...]:
    ids = tuple(_plugin_id(item, f"{path}[{i}]") for i, item in enumerate(_array(value, path)))
    if len(set(ids)) != len(ids):
        raise _reject(path, "contains duplicate plugin ids")
    return ids


def _target(value: JsonValue, path: str) -> ModuleName:
    text = _string(value, path, nonempty=True)
    parts = text.split(".")
    if (
        len(parts) < 2
        or parts[0] not in ("backend_logic", "backend_frontend")
        or not all(part.isidentifier() and not keyword.iskeyword(part) for part in parts)
    ):
        raise _reject(path, f"target {text!r} is not a dotted package below an application")
    # The platform's own boot closure is imported before any injection can be installed.
    if (
        text == "backend_logic.plugins"
        or text.startswith("backend_logic.plugins.")
        or text in ("backend_frontend.http.boot", "backend_frontend.http.supervisor")
    ):
        raise _reject(path, f"target {text!r} is inside the plugin platform's boot closure")
    return ModuleName(text)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: JsonValue) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _document(self) -> dict[str, JsonValue]:
        if self.container.document is None:
            raise RuntimeError("manifest decoding requires read_document first")
        return self.container.document

    def read_document(self) -> Self:
        """Exact top-level keys; `order`, `settings`, `frontend` and `python` are optional."""
        self.container.document = _object(
            self.container.input,
            "document",
            required={
                "schema_version",
                "id",
                "namespace",
                "name",
                "description",
                "license",
                "version",
                "authors",
                "requires",
                "permissions",
                "injections",
            },
            optional={"order", "settings", "frontend", "python"},
        )
        return self

    def decode_identity(self) -> Self:
        document = self._document()
        schema_version = document["schema_version"]
        if type(schema_version) is not int or schema_version != 2:
            raise _reject("schema_version", "must be the integer 2")
        self.container.plugin_id = _plugin_id(document["id"], "id")
        namespace = _string(document["namespace"], "namespace", nonempty=True)
        if not _NAMESPACE.fullmatch(namespace):
            raise _reject("namespace", f"invalid namespace {namespace!r}")
        self.container.namespace = Namespace(namespace)
        self.container.name = _string(document["name"], "name", nonempty=True)
        self.container.description = _string(document["description"], "description", nonempty=False)
        self.container.license = _string(document["license"], "license", nonempty=True)
        try:
            self.container.version = SemVer.parse(
                _string(document["version"], "version", nonempty=True)
            )
        except VersionError as error:
            raise _reject("version", str(error)) from None
        authors = tuple(
            _string(item, f"authors[{i}]", nonempty=True)
            for i, item in enumerate(_array(document["authors"], "authors"))
        )
        if not authors:
            raise _reject("authors", "must list at least one author")
        self.container.authors = authors
        return self

    def decode_relations(self) -> Self:
        document = self._document()
        own_id = self.container.plugin_id
        if own_id is None:
            raise RuntimeError("relations require decoded identity")
        requires: list[Requirement] = []
        for i, item in enumerate(_array(document["requires"], "requires")):
            path = f"requires[{i}]"
            entry = _object(item, path, required={"id", "version"}, optional=set())
            required_id = _plugin_id(entry["id"], f"{path}.id")
            try:
                constraint = VersionConstraint.parse(
                    _string(entry["version"], f"{path}.version", nonempty=False)
                )
            except VersionError as error:
                raise _reject(f"{path}.version", str(error)) from None
            requires.append(Requirement(required_id, constraint))
        required_ids = [item.plugin_id for item in requires]
        if len(set(required_ids)) != len(required_ids):
            raise _reject("requires", "lists a plugin more than once")
        if own_id in required_ids:
            raise _reject("requires", "a plugin cannot require itself")
        self.container.requires = tuple(requires)

        if "order" in document:
            order = _object(
                document["order"], "order", required={"before", "after"}, optional=set()
            )
            before = _plugin_ids(order["before"], "order.before")
            after = _plugin_ids(order["after"], "order.after")
        else:
            before, after = (), ()
        if own_id in before or own_id in after:
            raise _reject("order", "a plugin cannot order itself")
        if set(before) & set(after):
            raise _reject("order", "a plugin cannot be both before and after another")
        self.container.order = OrderHints(before=before, after=after)
        return self

    def decode_permissions(self) -> Self:
        permissions: list[Permission] = []
        for i, item in enumerate(_array(self._document()["permissions"], "permissions")):
            text = _string(item, f"permissions[{i}]", nonempty=True)
            permission = _PERMISSIONS.get(text)
            if permission is None:
                raise _reject(f"permissions[{i}]", f"unknown permission {text!r}")
            if permission in permissions:
                raise _reject("permissions", f"duplicate permission {text!r}")
            permissions.append(permission)
        self.container.permissions = tuple(permissions)
        return self

    def decode_injections(self) -> Self:
        """Targets are unique per plugin, except one `override` plus one `wrap` of a package.

        Nothing else may be injected inside a package this plugin adds: the added directory
        already is the whole package.
        """
        injections: list[Injection] = []
        for i, item in enumerate(_array(self._document()["injections"], "injections")):
            path = f"injections[{i}]"
            entry = _object(item, path, required={"target", "mode"}, optional={"on_error"})
            target = _target(entry["target"], f"{path}.target")
            mode = _string(entry["mode"], f"{path}.mode", nonempty=True)
            if mode == "wrap":
                raw_on_error = entry.get("on_error", "abort")
                on_error = _ON_ERROR.get(_string(raw_on_error, f"{path}.on_error", nonempty=True))
                if on_error is None:
                    raise _reject(f"{path}.on_error", "must be 'abort' or 'fallback'")
                injections.append(WrapInjection(target, on_error))
            elif "on_error" in entry:
                raise _reject(f"{path}.on_error", "is only allowed for mode 'wrap'")
            elif mode == "add":
                injections.append(AddInjection(target))
            elif mode == "override":
                injections.append(OverrideInjection(target))
            else:
                raise _reject(f"{path}.mode", "must be 'add', 'override' or 'wrap'")

        modes_by_target: dict[ModuleName, list[str]] = {}
        for injection in injections:
            modes_by_target.setdefault(injection.target, []).append(injection.mode)
        for target, modes in modes_by_target.items():
            if len(modes) > 1 and sorted(modes) != ["override", "wrap"]:
                raise _reject("injections", f"target {target!r} is injected more than once")
        for injection in injections:
            if not isinstance(injection, AddInjection):
                continue
            for other in injections:
                if other.target.startswith(injection.target + "."):
                    raise _reject(
                        "injections",
                        f"target {other.target!r} is inside package {injection.target!r} "
                        "that this plugin adds",
                    )
        self.container.injections = tuple(injections)
        return self

    def decode_extras(self) -> Self:
        document = self._document()
        settings: list[BooleanSetting] = []
        for i, item in enumerate(_array(document.get("settings", []), "settings")):
            path = f"settings[{i}]"
            entry = _object(
                item, path, required={"key", "type", "label", "default"}, optional=set()
            )
            key = _string(entry["key"], f"{path}.key", nonempty=True)
            if not _SETTING_KEY.fullmatch(key):
                raise _reject(f"{path}.key", f"invalid setting key {key!r}")
            if entry["type"] != "boolean":
                raise _reject(f"{path}.type", "only 'boolean' settings are supported")
            label = _object(entry["label"], f"{path}.label", required={"en"}, optional={"pt-BR"})
            pt_br = label.get("pt-BR")
            default = entry["default"]
            if type(default) is not bool:
                raise _reject(f"{path}.default", "must be a boolean")
            settings.append(
                BooleanSetting(
                    key=key,
                    label=SettingLabel(
                        en=_string(label["en"], f"{path}.label.en", nonempty=True),
                        pt_br=None
                        if pt_br is None
                        else _string(pt_br, f"{path}.label.pt-BR", nonempty=True),
                    ),
                    default=default,
                )
            )
        keys = [setting.key for setting in settings]
        if len(set(keys)) != len(keys):
            raise _reject("settings", "contains duplicate keys")
        self.container.settings = tuple(settings)

        raw_frontend = document.get("frontend")
        if raw_frontend is None:
            self.container.frontend = None
        else:
            entry = _object(raw_frontend, "frontend", required={"entry"}, optional=set())
            text = _string(entry["entry"], "frontend.entry", nonempty=True)
            relative = PurePosixPath(text)
            if (
                relative.is_absolute()
                or ".." in relative.parts
                or "\\" in text
                or str(relative) != text
                or relative.parts[0] != "frontend"
                or len(relative.parts) < 2
                or relative.suffix not in (".js", ".mjs")
            ):
                raise _reject("frontend.entry", "must be a .js/.mjs module path under frontend/")
            self.container.frontend = FrontendEntry(relative)
        self.container.frontend_decoded = True

        if "python" in document:
            python = _object(
                document["python"], "python", required={"dependencies"}, optional=set()
            )
            dependencies = tuple(
                _string(item, f"python.dependencies[{i}]", nonempty=True).strip()
                for i, item in enumerate(_array(python["dependencies"], "python.dependencies"))
            )
            if len(set(dependencies)) != len(dependencies):
                raise _reject("python.dependencies", "contains duplicates")
        else:
            dependencies = ()
        self.container.python_dependencies = dependencies
        return self

    def materialize(self) -> PluginManifest:
        c = self.container
        if (
            c.plugin_id is None
            or c.namespace is None
            or c.name is None
            or c.description is None
            or c.license is None
            or c.version is None
            or c.authors is None
            or c.requires is None
            or c.order is None
            or c.permissions is None
            or c.injections is None
            or c.settings is None
            or not c.frontend_decoded
            or c.python_dependencies is None
        ):
            raise RuntimeError("manifest decoding is incomplete")
        return PluginManifest(
            schema_version=2,
            plugin_id=c.plugin_id,
            namespace=c.namespace,
            name=c.name,
            description=c.description,
            license=c.license,
            version=c.version,
            authors=c.authors,
            requires=c.requires,
            order=c.order,
            permissions=c.permissions,
            injections=c.injections,
            settings=c.settings,
            frontend=c.frontend,
            python_dependencies=c.python_dependencies,
        )
