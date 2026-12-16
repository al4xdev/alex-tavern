from typing import Self

from backend_logic.catalog.presets.avatar import run as reading_avatar
from backend_logic.catalog.presets.avatar.contracts import Input as AvatarInput
from backend_logic.catalog.presets.errors import PresetValidationError
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ...errors import SessionNotFoundError
from ...state.load import run as loading
from .container import Container
from .contracts import Input, Portrait, PortraitInvalidError, PortraitUnavailableError


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def load(self, *, store: FileStore) -> Self:
        """Caller holds the session lock."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Reader avatars require input")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.state = state
        return self

    def select_eligible(self) -> Self:
        initial, state = self.container.input, self.container.state
        if initial is None or state is None:
            raise RuntimeError("Reader avatar eligibility requires loaded state")
        viewer_id = state.control.controlled_character_id
        if viewer_id not in state.characters:
            raise ValueError("Reader viewer must be a registered actor")
        eligible = (viewer_id,)
        if initial.actor_id is not None:
            if initial.actor_id not in eligible:
                raise PortraitUnavailableError(initial.actor_id)
            eligible = (initial.actor_id,)
        self.container.eligible = eligible
        return self

    async def read_portraits(
        self, *, store: FileStore, assets: FileStore, locks: LockRegistry
    ) -> Self:
        """Listing skips missing avatars; serving one reports it unavailable."""
        initial, state, eligible = (
            self.container.input,
            self.container.state,
            self.container.eligible,
        )
        if initial is None or state is None or eligible is None:
            raise RuntimeError("Reader portraits require eligibility")
        portraits: list[Portrait] = []
        for actor_id in sorted(eligible):
            preset_name = state.character_preset_ids.get(actor_id)
            if preset_name is None:
                if initial.actor_id is not None:
                    raise PortraitUnavailableError(actor_id)
                continue
            try:
                image = await reading_avatar.run(
                    AvatarInput(name=str(preset_name)), store=store, assets=assets, locks=locks
                )
            except PresetValidationError as error:
                raise PortraitInvalidError(actor_id) from error
            except FileNotFoundError:
                if initial.actor_id is not None:
                    raise PortraitUnavailableError(actor_id) from None
                continue
            portraits.append(Portrait(actor_id, image))
        self.container.portraits = tuple(portraits)
        return self

    def materialize(self) -> tuple[Portrait, ...]:
        if self.container.portraits is None:
            raise RuntimeError("Reader avatars were not read")
        return self.container.portraits
