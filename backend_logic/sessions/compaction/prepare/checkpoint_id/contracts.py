from dataclasses import dataclass


@dataclass(frozen=True)
class Input:
    """Names of the files already in the session backups directory (caller lists, under lock)."""

    file_names: tuple[str, ...]


type Output = str
