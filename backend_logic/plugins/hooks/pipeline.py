from collections.abc import Awaitable, Callable
from typing import Self

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.manifest.contracts import HookName
from backend_logic.presentation.contracts import OutputContext, OutputFilter, OutputTexts
from backend_logic.roles.character.act.contracts import CharacterOutput
from backend_logic.roles.director.beat.contracts import DirectorBeatProposal
from backend_logic.sessions.presentation.contracts import MoveSuggestion
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.turn.beat.contracts import SchemaExtension
from backend_logic.sessions.turn.input.contracts import InputContext, InputFilter, InputTexts
from backend_logic.world.characters.contracts import ActorId

from .container import Container
from .contracts import (
    HOOK_CRASH_POLICY,
    CharacterCallHandler,
    CharacterOutputHandler,
    EngineInputHandler,
    EngineOutputHandler,
    HookFailureCallback,
    Input,
    NarratorCallHandler,
    NarratorContextHandler,
    NarratorOutputHandler,
    NarratorResultHandler,
    NarratorSchemaHandler,
    SuggestionsOutputHandler,
    TurnAfterCommitHandler,
    TurnBeforeCommitHandler,
)


class _RegistryInputFilter:
    def __init__(self, registry: HookRegistry) -> None:
        self._registry = registry

    async def filter(self, initial: InputTexts, *, context: InputContext) -> InputTexts:
        return await self._registry.run_engine_input(initial, context)


class _RegistryOutputFilter:
    def __init__(self, registry: HookRegistry) -> None:
        self._registry = registry

    async def filter(self, initial: OutputTexts, *, context: OutputContext) -> OutputTexts:
        return await self._registry.run_engine_output(initial, context)


class HookRegistry:
    def __init__(self, *, on_failure: HookFailureCallback | None = None) -> None:
        self._on_failure = on_failure
        self.disabled_for_boot: set[PluginId] = set()
        self._engine_input: list[tuple[PluginId, EngineInputHandler]] = []
        self._engine_output: list[tuple[PluginId, EngineOutputHandler]] = []
        self._narrator_context: list[tuple[PluginId, NarratorContextHandler]] = []
        self._narrator_schema: list[tuple[PluginId, NarratorSchemaHandler]] = []
        self._narrator_call: list[tuple[PluginId, NarratorCallHandler]] = []
        self._narrator_output: list[tuple[PluginId, NarratorOutputHandler]] = []
        self._narrator_result: list[tuple[PluginId, NarratorResultHandler]] = []
        self._character_call: list[tuple[PluginId, CharacterCallHandler]] = []
        self._character_output: list[tuple[PluginId, CharacterOutputHandler]] = []
        self._suggestions_output: list[tuple[PluginId, SuggestionsOutputHandler]] = []
        self._turn_before_commit: list[tuple[PluginId, TurnBeforeCommitHandler]] = []
        self._turn_after_commit: list[tuple[PluginId, TurnAfterCommitHandler]] = []

    def as_input_filter(self) -> InputFilter:
        return _RegistryInputFilter(self)

    def as_output_filter(self) -> OutputFilter:
        return _RegistryOutputFilter(self)

    def on_engine_input(self, plugin_id: PluginId, handler: EngineInputHandler) -> None:
        self._engine_input.append((plugin_id, handler))

    def on_engine_output(self, plugin_id: PluginId, handler: EngineOutputHandler) -> None:
        self._engine_output.append((plugin_id, handler))

    def on_narrator_context(self, plugin_id: PluginId, handler: NarratorContextHandler) -> None:
        self._narrator_context.append((plugin_id, handler))

    def on_narrator_schema(self, plugin_id: PluginId, handler: NarratorSchemaHandler) -> None:
        self._narrator_schema.append((plugin_id, handler))

    def on_narrator_call(self, plugin_id: PluginId, handler: NarratorCallHandler) -> None:
        self._narrator_call.append((plugin_id, handler))

    def on_narrator_output(self, plugin_id: PluginId, handler: NarratorOutputHandler) -> None:
        self._narrator_output.append((plugin_id, handler))

    def on_narrator_result(self, plugin_id: PluginId, handler: NarratorResultHandler) -> None:
        self._narrator_result.append((plugin_id, handler))

    def on_character_call(self, plugin_id: PluginId, handler: CharacterCallHandler) -> None:
        self._character_call.append((plugin_id, handler))

    def on_character_output(self, plugin_id: PluginId, handler: CharacterOutputHandler) -> None:
        self._character_output.append((plugin_id, handler))

    def on_suggestions_output(self, plugin_id: PluginId, handler: SuggestionsOutputHandler) -> None:
        self._suggestions_output.append((plugin_id, handler))

    def on_turn_before_commit(self, plugin_id: PluginId, handler: TurnBeforeCommitHandler) -> None:
        self._turn_before_commit.append((plugin_id, handler))

    def on_turn_after_commit(self, plugin_id: PluginId, handler: TurnAfterCommitHandler) -> None:
        self._turn_after_commit.append((plugin_id, handler))

    def remove_plugin(self, plugin_id: PluginId) -> None:
        self._engine_input = [(pid, h) for pid, h in self._engine_input if pid != plugin_id]
        self._engine_output = [(pid, h) for pid, h in self._engine_output if pid != plugin_id]
        self._narrator_context = [(pid, h) for pid, h in self._narrator_context if pid != plugin_id]
        self._narrator_schema = [(pid, h) for pid, h in self._narrator_schema if pid != plugin_id]
        self._narrator_call = [(pid, h) for pid, h in self._narrator_call if pid != plugin_id]
        self._narrator_output = [(pid, h) for pid, h in self._narrator_output if pid != plugin_id]
        self._narrator_result = [(pid, h) for pid, h in self._narrator_result if pid != plugin_id]
        self._character_call = [(pid, h) for pid, h in self._character_call if pid != plugin_id]
        self._character_output = [(pid, h) for pid, h in self._character_output if pid != plugin_id]
        self._suggestions_output = [
            (pid, h) for pid, h in self._suggestions_output if pid != plugin_id
        ]
        self._turn_before_commit = [
            (pid, h) for pid, h in self._turn_before_commit if pid != plugin_id
        ]
        self._turn_after_commit = [
            (pid, h) for pid, h in self._turn_after_commit if pid != plugin_id
        ]

    def _notify_failure(self, plugin_id: PluginId, hook: HookName, error: Exception) -> None:
        if self._on_failure is not None:
            self._on_failure(plugin_id, hook, HOOK_CRASH_POLICY[hook], error)

    def _handle_pre_commit_failure(
        self, plugin_id: PluginId, hook: HookName, error: Exception
    ) -> None:
        self.disabled_for_boot.add(plugin_id)
        self.remove_plugin(plugin_id)
        self._notify_failure(plugin_id, hook, error)

    def _handle_post_commit_failure(
        self, plugin_id: PluginId, hook: HookName, error: Exception
    ) -> None:
        self.disabled_for_boot.add(plugin_id)
        self.remove_plugin(plugin_id)
        self._notify_failure(plugin_id, hook, error)

    async def run_engine_input(self, initial: InputTexts, context: InputContext) -> InputTexts:
        current = initial
        for plugin_id, handler in list(self._engine_input):
            if plugin_id in self.disabled_for_boot:
                continue
            try:
                updated = await handler(current, context)
                initial.validate_transform(updated)
            except Exception as err:
                self._notify_failure(plugin_id, "engine.input", err)
                raise
            current = updated
        return current

    async def run_engine_output(self, initial: OutputTexts, context: OutputContext) -> OutputTexts:
        current = initial
        for plugin_id, handler in list(self._engine_output):
            if plugin_id in self.disabled_for_boot:
                continue
            try:
                updated = await handler(current, context)
                initial.validate_transform(updated)
            except Exception as err:
                self._notify_failure(plugin_id, "engine.output", err)
                raise
            current = updated
        return current

    async def run_narrator_context(
        self, lines: list[str], state: SessionState, turn_number: int
    ) -> list[str]:
        current = lines
        for plugin_id, handler in list(self._narrator_context):
            if plugin_id in self.disabled_for_boot:
                continue
            try:
                current = await handler(current, state, turn_number)
            except Exception as err:
                self._handle_pre_commit_failure(plugin_id, "narrator.context", err)
                raise
        return current

    async def run_narrator_schema(
        self, ext: SchemaExtension, state: SessionState, turn_number: int
    ) -> SchemaExtension:
        current = ext
        for plugin_id, handler in list(self._narrator_schema):
            if plugin_id in self.disabled_for_boot:
                continue
            try:
                current = await handler(current, state, turn_number)
            except Exception as err:
                self._handle_pre_commit_failure(plugin_id, "narrator.schema", err)
                raise
        return current

    async def run_narrator_call(
        self,
        inner: Callable[[], Awaitable[DirectorBeatProposal]],
        state: SessionState,
        turn_number: int,
    ) -> DirectorBeatProposal:
        attributed_error: Exception | None = None

        async def guarded_inner() -> DirectorBeatProposal:
            nonlocal attributed_error
            try:
                return await inner()
            except Exception as err:
                attributed_error = err
                raise

        current_next: Callable[[], Awaitable[DirectorBeatProposal]] = guarded_inner
        for plugin_id, handler in reversed(list(self._narrator_call)):
            if plugin_id in self.disabled_for_boot:
                continue
            prev_next = current_next

            async def wrapped(
                pid: PluginId = plugin_id,
                h: NarratorCallHandler = handler,
                nxt: Callable[[], Awaitable[DirectorBeatProposal]] = prev_next,
            ) -> DirectorBeatProposal:
                nonlocal attributed_error
                try:
                    return await h(nxt, state, turn_number)
                except Exception as err:
                    if err is not attributed_error:
                        attributed_error = err
                        self._handle_pre_commit_failure(pid, "narrator.call", err)
                    raise

            current_next = wrapped

        return await current_next()

    async def run_narrator_output(
        self, proposal: DirectorBeatProposal, state: SessionState, turn_number: int
    ) -> DirectorBeatProposal:
        current = proposal
        for plugin_id, handler in list(self._narrator_output):
            if plugin_id in self.disabled_for_boot:
                continue
            try:
                current = await handler(current, state, turn_number)
            except Exception as err:
                self._handle_pre_commit_failure(plugin_id, "narrator.output", err)
                raise
        return current

    async def run_narrator_result(
        self, state: SessionState, proposal: DirectorBeatProposal, turn_number: int
    ) -> SessionState:
        current = state
        for plugin_id, handler in list(self._narrator_result):
            if plugin_id in self.disabled_for_boot:
                continue
            try:
                current = await handler(current, proposal, turn_number)
            except Exception as err:
                self._handle_pre_commit_failure(plugin_id, "narrator.result", err)
                raise
        return current

    async def run_character_call(
        self,
        inner: Callable[[], Awaitable[CharacterOutput]],
        state: SessionState,
        character_id: ActorId,
        turn_number: int,
    ) -> CharacterOutput:
        attributed_error: Exception | None = None

        async def guarded_inner() -> CharacterOutput:
            nonlocal attributed_error
            try:
                return await inner()
            except Exception as err:
                attributed_error = err
                raise

        current_next: Callable[[], Awaitable[CharacterOutput]] = guarded_inner
        for plugin_id, handler in reversed(list(self._character_call)):
            if plugin_id in self.disabled_for_boot:
                continue
            prev_next = current_next

            async def wrapped(
                pid: PluginId = plugin_id,
                h: CharacterCallHandler = handler,
                nxt: Callable[[], Awaitable[CharacterOutput]] = prev_next,
            ) -> CharacterOutput:
                nonlocal attributed_error
                try:
                    return await h(nxt, state, character_id, turn_number)
                except Exception as err:
                    if err is not attributed_error:
                        attributed_error = err
                        self._handle_pre_commit_failure(pid, "character.call", err)
                    raise

            current_next = wrapped

        return await current_next()

    async def run_character_output(
        self,
        output: CharacterOutput,
        state: SessionState,
        character_id: ActorId,
        turn_number: int,
    ) -> CharacterOutput:
        current = output
        for plugin_id, handler in list(self._character_output):
            if plugin_id in self.disabled_for_boot:
                continue
            try:
                current = await handler(current, state, character_id, turn_number)
            except Exception as err:
                self._handle_pre_commit_failure(plugin_id, "character.output", err)
                raise
        return current

    async def run_suggestions_output(
        self,
        suggestions: list[MoveSuggestion],
        state: SessionState,
        target_id: ActorId,
    ) -> list[MoveSuggestion]:
        current = suggestions
        for plugin_id, handler in list(self._suggestions_output):
            if plugin_id in self.disabled_for_boot:
                continue
            try:
                current = await handler(current, state, target_id)
            except Exception as err:
                self._handle_pre_commit_failure(plugin_id, "suggestions.output", err)
                raise
        return current

    async def run_turn_before_commit(self, state: SessionState) -> SessionState:
        current = state
        for plugin_id, handler in list(self._turn_before_commit):
            if plugin_id in self.disabled_for_boot:
                continue
            try:
                current = await handler(current)
            except Exception as err:
                self._handle_pre_commit_failure(plugin_id, "turn.before_commit", err)
                raise
        return current

    async def run_turn_after_commit(self, state: SessionState) -> None:
        for plugin_id, handler in list(self._turn_after_commit):
            if plugin_id in self.disabled_for_boot:
                continue
            try:
                await handler(state)
            except Exception as err:
                self._handle_post_commit_failure(plugin_id, "turn.after_commit", err)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def build(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("HookRegistry pipe has no input")
        self.container.stage = "ready"
        return self

    def materialize(self) -> HookRegistry:
        if self.container.stage != "ready" or self.container.input is None:
            raise RuntimeError("HookRegistry pipe has not been built")
        return HookRegistry(on_failure=self.container.input.on_failure)
