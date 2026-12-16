"""Backend command routes: the admitted catalog and execution under the session lock.

Wire of the source (`src/main.py` 632-660): `GET /commands` lists every admitted command as
its schema-v2 descriptor plus `plugin_id`, `plugin_name` and `plugin_version`;
`POST /session/{id}/commands/{name}` answers the execution envelope, 404 for
`command_not_found`/`session_not_found`, 422 for any other CommandError and 500
`command_failed` otherwise, each with `{code, message, field}` (500 without `field`).
"""

from dataclasses import field

from fastapi import FastAPI, HTTPException
from pydantic import ConfigDict
from pydantic.dataclasses import dataclass as pydantic_dataclass

from backend_logic.commands.catalog.run import run as run_catalog
from backend_logic.commands.contracts import (
    CommandError,
    Descriptor,
    FileInput,
    LocalizedTerms,
    LocalizedText,
)
from backend_logic.commands.execute.contracts import Input as ExecuteInput
from backend_logic.commands.execute.contracts import Submission, SubmittedFile
from backend_logic.commands.execute.run import run as run_execute_command
from backend_logic.sessions.state.contracts import SessionId

from .contracts import AppDependencies, JsonValue


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class CommandFileBody:
    """Source main.CommandFileInput (StrictModel)."""

    name: str
    data_base64: str
    media_type: str = "application/octet-stream"


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class CommandRequestBody:
    """Source main.CommandRequest (StrictModel)."""

    values: dict[str, str] = field(default_factory=dict)
    files: dict[str, CommandFileBody] = field(default_factory=dict)


def _text(value: LocalizedText) -> dict[str, JsonValue]:
    return {"en": value.en, "pt-BR": value.pt_br}


def _terms(value: LocalizedTerms) -> dict[str, JsonValue]:
    return {"en": list(value.en), "pt-BR": list(value.pt_br)}


def _descriptor(descriptor: Descriptor) -> dict[str, JsonValue]:
    """The source's normalized descriptor document, key for key."""
    inputs: list[JsonValue] = []
    for item in descriptor.inputs:
        encoded: dict[str, JsonValue] = {
            "name": item.name,
            "type": item.type,
            "required": item.required,
            "label": _text(item.label),
            "hint": _text(item.hint),
        }
        if isinstance(item, FileInput):
            encoded["accept"] = list(item.accept)
            encoded["max_bytes"] = item.max_bytes
        inputs.append(encoded)
    return {
        "name": descriptor.name,
        "title": _text(descriptor.title),
        "summary": _text(descriptor.summary),
        "icon": descriptor.icon,
        "aliases": _terms(descriptor.aliases),
        "keywords": _terms(descriptor.keywords),
        "inputs": inputs,
        "result_kind": descriptor.result_kind,
    }


def catalog_documents() -> list[JsonValue]:
    """The admitted command catalog as listed by `/commands` and by the `/plugins` status."""
    return [
        {
            **_descriptor(command.descriptor),
            "plugin_id": command.plugin_id,
            "plugin_name": command.plugin_name,
            "plugin_version": command.plugin_version,
        }
        for command in run_catalog().commands
    ]


def register_command_routes(app: FastAPI, deps: AppDependencies) -> None:
    @app.get("/commands")
    async def list_commands() -> dict[str, JsonValue]:
        return {"schema_version": 2, "commands": catalog_documents()}

    @app.post("/session/{session_id}/commands/{command_name}")
    async def execute_command(
        session_id: str, command_name: str, body: CommandRequestBody | None = None
    ) -> dict[str, JsonValue]:
        # The source required a body (FastAPI 422 when absent); an absent body is read as the
        # empty request here so an unknown command still answers 404 without one.
        submitted = body if body is not None else CommandRequestBody()
        try:
            executed = await run_execute_command(
                ExecuteInput(
                    SessionId(session_id),
                    command_name,
                    Submission(
                        dict(submitted.values),
                        {
                            name: SubmittedFile(item.name, item.media_type, item.data_base64)
                            for name, item in submitted.files.items()
                        },
                    ),
                ),
                store=deps.runtime.store,
                locks=deps.runtime.locks,
                new_operation_id=deps.new_operation_id,
                log=deps.events,
            )
        except CommandError as error:
            status = 404 if error.code in {"command_not_found", "session_not_found"} else 422
            raise HTTPException(
                status_code=status,
                detail={"code": error.code, "message": str(error), "field": error.field},
            ) from error
        except Exception as error:
            raise HTTPException(
                status_code=500,
                detail={
                    "code": "command_failed",
                    "message": str(error) or "The command could not be completed.",
                },
            ) from error
        return {
            "status": "ok",
            "operation_id": executed.operation_id,
            "command": executed.command,
            "plugin_id": executed.plugin_id,
            "plugin_version": executed.plugin_version,
            "result_kind": executed.result_kind,
            "result": executed.result,
        }
