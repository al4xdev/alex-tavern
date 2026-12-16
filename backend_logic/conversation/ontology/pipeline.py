import re
from typing import Self

from .container import Container, Stage
from .contracts import Input

OPERATOR_ONTOLOGY_PATTERNS: tuple[str, ...] = (
    r"\bthe player\b",
    r"\bplayer'?s\b",
    r"\bplayer[-\s]controlled\b",
    r"\bcontrolled by (?:the |a |an )?(?:player|human|user|operator)\b",
    r"\bhuman[-\s]controlled\b",
    r"\bthe human\b",
    r"\bthe user\b",
    r"\bthe operator\b",
    r"\bo jogador\b",
    r"\ba jogadora\b",
    r"\bdo jogador\b",
    r"\bagência humana\b",
    r"\bcontrolado pel[oa] (?:jogador|usuári[oa]|humano)\b",
    r"\bo usuári[oa]\b",
    r"\bo operador\b",
    r"PROTAGONIST\s*[—-]",
    r"\bnever an expected actor\b",
    r"\bpertencem?\s+(?:sempre\s+)?(?:ao|à|a)\s+(?:humano|humana|jogador|jogadora|usuári[oa]|operador)\b",
    r"\bbelongs?\s+(?:always\s+)?to\s+the\s+(?:human|player|user|operator)\b",
    r"\bnenhum agente\b[^.]{0,80}\b(?:escolhe|decide|controla)\b",
    r"\bno agent\b[^.]{0,80}\b(?:chooses|decides|controls)\b",
    r"\bnão decida\b[^.]{0,60}\bescolhas de\b",
    r"\bdo not decide\b[^.]{0,60}\bchoices of\b",
    r"\breturn(?:ing)?\s+control\b",
    r"\bdevolver o controle\b",
    r"\blast input\b",
    r"\búltima entrada\b",
    r"\bfora da ficção\b",
    r"\boutside the fiction\b",
    r"\bhuman operator\b",
    r"\boperador humano\b",
)

_COMPILED = tuple(re.compile(pattern, re.IGNORECASE) for pattern in OPERATOR_ONTOLOGY_PATTERNS)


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
            raise RuntimeError(f"Ontology scan requires stage {stage}")

    def scan(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Ontology scan requires input")
        self.container.hits = [
            match.group(0) for pattern in _COMPILED for match in pattern.finditer(initial.text)
        ]
        self.container.stage = "scanned"
        return self

    def materialize(self) -> list[str]:
        self._require("scanned")
        if self.container.hits is None:
            raise RuntimeError("Ontology scan has not completed")
        return self.container.hits
