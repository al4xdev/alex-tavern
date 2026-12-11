"""Strict decoding of one Experience document (original `parse_experience`)."""

from typing import Self

from backend_logic.plugins.contracts import PluginId, parse_plugin_id
from backend_logic.plugins.experiences.contracts import (
    Experience,
    ExperienceError,
    ExperiencePlugin,
    parse_experience_id,
)
from backend_logic.plugins.package.version import SemVer, VersionError
from backend_logic.storage.files import JsonValue

from .container import Container

_KEYS = {"schema_version", "id", "name", "description", "image", "plugins"}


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
            raise RuntimeError("the Experience document has not been read")
        return self.container.document

    def read_document(self) -> Self:
        document = self.container.input
        if not isinstance(document, dict) or set(document) != _KEYS:
            raise ExperienceError("Experience fields must match the version 1 schema exactly")
        # bool is an int subclass; the original compared with `!= 1`, which True passes.
        if type(document["schema_version"]) is not int or document["schema_version"] != 1:
            raise ExperienceError("schema_version must be 1")
        self.container.document = document
        return self

    def decode_identity(self) -> Self:
        document = self._document()
        raw_id = document["id"]
        experience_id = parse_experience_id(raw_id) if isinstance(raw_id, str) else None
        if experience_id is None:
            raise ExperienceError("id is invalid")
        texts: list[str] = []
        for key in ("name", "description", "image"):
            value = document[key]
            if not isinstance(value, str):
                raise ExperienceError(f"{key} must be a string")
            texts.append(value)
        self.container.experience_id = experience_id
        self.container.name, self.container.description, self.container.image = texts
        return self

    def decode_plugins(self) -> Self:
        raw_plugins = self._document()["plugins"]
        if not isinstance(raw_plugins, list):
            raise ExperienceError("plugins must be an array")
        plugins: list[ExperiencePlugin] = []
        seen: set[PluginId] = set()
        for index, raw in enumerate(raw_plugins):
            if not isinstance(raw, dict) or set(raw) != {"id", "version", "config"}:
                raise ExperienceError(f"plugins[{index}] is invalid")
            raw_id = raw["id"]
            plugin_id = parse_plugin_id(raw_id) if isinstance(raw_id, str) else None
            if plugin_id is None or plugin_id in seen:
                raise ExperienceError(f"plugins[{index}].id is invalid or duplicated")
            raw_version = raw["version"]
            version: SemVer | None = None
            if raw_version is not None:
                if not isinstance(raw_version, str):
                    raise ExperienceError(f"plugins[{index}].version must be string or null")
                try:
                    version = SemVer.parse(raw_version)
                except VersionError as error:
                    raise ExperienceError(f"plugins[{index}].version: {error}") from None
            config = raw["config"]
            if not isinstance(config, dict):
                raise ExperienceError(f"plugins[{index}].config must be an object")
            seen.add(plugin_id)
            plugins.append(ExperiencePlugin(plugin_id, version, config))
        self.container.plugins = tuple(plugins)
        return self

    def materialize(self) -> Experience:
        c = self.container
        if (
            c.experience_id is None
            or c.name is None
            or c.description is None
            or c.image is None
            or c.plugins is None
        ):
            raise RuntimeError("Experience decoding is incomplete")
        return Experience(c.experience_id, c.name, c.description, c.image, c.plugins)
