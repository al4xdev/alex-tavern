from dataclasses import dataclass


@dataclass
class Input:
    name: str


@dataclass
class Output:
    name: str
    removed: bool
