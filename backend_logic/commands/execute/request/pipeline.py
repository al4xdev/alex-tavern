import base64
import binascii
from typing import Self

from ...contracts import CommandError, CommandFile, CommandRequest, FileInput
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("request admission requires input")
        return self.container.input

    def reject_unknown(self) -> Self:
        initial = self._input()
        value_names = {item.name for item in initial.inputs if not isinstance(item, FileInput)}
        file_names = {item.name for item in initial.inputs if isinstance(item, FileInput)}
        if set(initial.submission.values) - value_names:
            raise CommandError("unknown_value", "The command contains an unknown value.")
        if set(initial.submission.files) - file_names:
            raise CommandError("unknown_file", "The command contains an unknown file field.")
        self.container.checked_names = True
        return self

    def admit_values(self) -> Self:
        """Every text input gets a stripped value; absent counts as empty."""
        if not self.container.checked_names:
            raise RuntimeError("values are admitted after unknown names are refused")
        initial = self._input()
        values: dict[str, str] = {}
        for item in initial.inputs:
            if isinstance(item, FileInput):
                continue
            value = initial.submission.values.get(item.name, "").strip()
            if item.required and not value:
                raise CommandError("required", "This input is required.", field=item.name)
            values[item.name] = value
        self.container.values = values
        return self

    def admit_files(self) -> Self:
        if self.container.values is None:
            raise RuntimeError("files are admitted after the values")
        initial = self._input()
        for item in initial.inputs:
            if not isinstance(item, FileInput):
                continue
            submitted = initial.submission.files.get(item.name)
            if submitted is None:
                if item.required:
                    raise CommandError("required", "This file is required.", field=item.name)
                continue
            try:
                data = base64.b64decode(submitted.data_base64, validate=True)
            except (ValueError, binascii.Error) as error:
                raise CommandError(
                    "invalid_file", "The selected file could not be read.", field=item.name
                ) from error
            if len(data) > item.max_bytes:
                raise CommandError(
                    "file_too_large",
                    f"The selected file exceeds {item.max_bytes} bytes.",
                    field=item.name,
                )
            self.container.files[item.name] = CommandFile(
                submitted.name, submitted.media_type, data
            )
        self.container.files_done = True
        return self

    def materialize(self) -> CommandRequest:
        if self.container.values is None or not self.container.files_done:
            raise RuntimeError("request admission is incomplete")
        return CommandRequest(dict(self.container.values), dict(self.container.files))
