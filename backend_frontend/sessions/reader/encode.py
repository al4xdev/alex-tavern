"""Wire spelling/copying only; visibility and text selection stay in backend_logic."""

from backend_logic.sessions.reader.contracts import ReaderState

from .contracts import ReaderStateDocument


def encode(initial: ReaderState) -> ReaderStateDocument:
    return {
        "session_id": initial.session_id,
        "viewer": {"routingId": initial.viewer.routing_id, "label": initial.viewer.label},
        "actors": [
            {"routingId": actor.routing_id, "label": actor.label} for actor in initial.actors
        ],
        "pendingDecisions": [
            {
                "respondingTo": item.responding_to,
                "question": item.question,
                "sourceRefs": list(item.source_refs),
            }
            for item in initial.pending_decisions
        ],
        "revision": initial.revision,
        "scene": {
            "location": initial.scene.location,
            "time_of_day": initial.scene.time_of_day,
            "present_characters": list(initial.scene.present_characters),
            "positions": dict(initial.scene.positions),
            "zones": {zone: list(reachable) for zone, reachable in initial.scene.zones.items()},
        },
        "history": [
            {
                "turn_number": item.turn_number,
                "speaker": item.speaker,
                "speakerRoutingId": item.speaker_routing_id,
                "content": item.content,
                "content_type": item.content_type,
                "audience": list(item.audience) if item.audience is not None else None,
                "audience_origin": item.audience_origin,
                "input_transformed": item.input_transformed,
            }
            for item in initial.history
        ],
        "tags": [
            {
                "entityKey": item.entity_key,
                "dimension": item.dimension,
                "value": item.value,
                "knowledgeKind": item.knowledge_kind,
                "sourceReference": item.source_reference,
            }
            for item in initial.tags
        ],
        "events": [
            {
                "occurrenceKey": item.occurrence_key,
                "sourceReference": item.source_reference,
                "sourceFront": item.source_front,
                "eventKind": item.event_kind,
                "content": item.content,
                "audienceNames": list(item.audience_names),
                "turn_number": item.turn_number,
            }
            for item in initial.events
        ],
        "canUndo": initial.can_undo,
        "compactionDepth": initial.compaction_depth,
    }
