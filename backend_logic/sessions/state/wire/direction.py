"""Director direction, persisted under the Source key `roteiro` (models.py 344, dict_to_roteiro).

Act legality (positive duration with nonblank world_event, act index bounds) is the
Source's `dict_to_roteiro` admission; it is not repeated here.
"""

from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, array
from backend_logic.world.direction.contracts import Act, Direction

ACT = ("act_id", "summary", "exit_condition", "duration_ticks", "world_event")
DIRECTION = ("premise", "acts", "act_index", "act_started_tick")


def decode_direction(value: JsonValue, path: str) -> Direction | None:
    if value is None:
        return None
    fields = Fields(value, path, DIRECTION)
    acts: list[Act] = []
    for index, item in enumerate(array(fields.value("acts"), fields.at("acts"))):
        act = Fields(item, f"{fields.at('acts')}[{index}]", ACT)
        acts.append(
            Act(
                act.string("act_id"),
                act.string("summary"),
                act.string("exit_condition"),
                act.integer("duration_ticks"),
                act.string("world_event"),
            )
        )
    return Direction(
        fields.string("premise"),
        acts,
        fields.integer("act_index"),
        fields.integer("act_started_tick"),
    )


def encode_direction(value: Direction | None) -> JsonValue:
    if value is None:
        return None
    return {
        "premise": value.premise,
        "acts": [
            {
                "act_id": act.act_id,
                "summary": act.summary,
                "exit_condition": act.exit_condition,
                "duration_ticks": act.duration_ticks,
                "world_event": act.world_event,
            }
            for act in value.acts
        ],
        "act_index": value.act_index,
        "act_started_tick": value.act_started_tick,
    }
