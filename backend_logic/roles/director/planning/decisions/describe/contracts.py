from typing import TypedDict


class PublicDecision(TypedDict):
    actor_ref: str
    front: str | None
    question: str
    depends_on_events: list[str]


class DecisionEnvelope(TypedDict):
    front: str | None
    decisions: list[PublicDecision]
