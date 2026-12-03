from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.manifest.contracts import HookName
from backend_logic.presentation.contracts import OutputContext, OutputTexts
from backend_logic.roles.character.act.contracts import CharacterOutput
from backend_logic.roles.director.beat.contracts import DirectorBeatProposal
from backend_logic.sessions.presentation.contracts import MoveSuggestion
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.turn.beat.contracts import SchemaExtension
from backend_logic.sessions.turn.input.contracts import InputContext, InputTexts
from backend_logic.world.characters.contracts import ActorId

type CrashPolicy = Literal[
    "pre_commit_disable_and_raise",
    "post_commit_disable_and_swallow",
    "input_filter_abort_keep_enabled",
    "output_filter_retain_keep_enabled",
]

HOOK_CRASH_POLICY: dict[HookName, CrashPolicy] = {
    "engine.input": "input_filter_abort_keep_enabled",
    "engine.output": "output_filter_retain_keep_enabled",
    "narrator.context": "pre_commit_disable_and_raise",
    "narrator.schema": "pre_commit_disable_and_raise",
    "narrator.call": "pre_commit_disable_and_raise",
    "narrator.output": "pre_commit_disable_and_raise",
    "narrator.result": "pre_commit_disable_and_raise",
    "character.call": "pre_commit_disable_and_raise",
    "character.output": "pre_commit_disable_and_raise",
    "suggestions.output": "pre_commit_disable_and_raise",
    "turn.before_commit": "pre_commit_disable_and_raise",
    "turn.after_commit": "post_commit_disable_and_swallow",
    "undo.before_commit": "pre_commit_disable_and_raise",
    "undo.after_commit": "post_commit_disable_and_swallow",
    "compaction.before_commit": "pre_commit_disable_and_raise",
    "compaction.after_commit": "post_commit_disable_and_swallow",
}


class HookFailureCallback(Protocol):
    def __call__(
        self,
        plugin_id: PluginId,
        hook: HookName,
        policy: CrashPolicy,
        error: Exception,
        /,
    ) -> None: ...


type EngineInputHandler = Callable[[InputTexts, InputContext], Awaitable[InputTexts]]
type EngineOutputHandler = Callable[[OutputTexts, OutputContext], Awaitable[OutputTexts]]
type NarratorContextHandler = Callable[[list[str], SessionState, int], Awaitable[list[str]]]
type NarratorSchemaHandler = Callable[
    [SchemaExtension, SessionState, int], Awaitable[SchemaExtension]
]
type NarratorCallHandler = Callable[
    [Callable[[], Awaitable[DirectorBeatProposal]], SessionState, int],
    Awaitable[DirectorBeatProposal],
]
type NarratorOutputHandler = Callable[
    [DirectorBeatProposal, SessionState, int], Awaitable[DirectorBeatProposal]
]
type NarratorResultHandler = Callable[
    [SessionState, DirectorBeatProposal, int], Awaitable[SessionState]
]
type CharacterCallHandler = Callable[
    [Callable[[], Awaitable[CharacterOutput]], SessionState, ActorId, int],
    Awaitable[CharacterOutput],
]
type CharacterOutputHandler = Callable[
    [CharacterOutput, SessionState, ActorId, int], Awaitable[CharacterOutput]
]
type SuggestionsOutputHandler = Callable[
    [list[MoveSuggestion], SessionState, ActorId], Awaitable[list[MoveSuggestion]]
]
type TurnBeforeCommitHandler = Callable[[SessionState], Awaitable[SessionState]]
type TurnAfterCommitHandler = Callable[[SessionState], Awaitable[None]]


@dataclass(frozen=True, repr=False)
class Input:
    on_failure: HookFailureCallback | None = None
