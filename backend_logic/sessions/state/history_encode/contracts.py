from dataclasses import dataclass


@dataclass(frozen=True, repr=False)
class HistoryImage:
    # Full schema35 history object, UTF-8, sorted keys, compact separators, Unicode.
    canonical_json: bytes
