"""Ready-resource registration/selection preserve identities without invoking behavior."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Never

import httpx
import pytest

from backend_logic.llm.credentials.contracts import Credentials
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Extension
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.request.contracts import AdapterInput, PreparedRequest
from backend_logic.llm.response.extract.contracts import ExtractedResponse
from backend_logic.llm.target.contracts import EffectiveTarget, TargetConfiguration
from backend_logic.llm.transport.envelope.contracts import Output as Envelope
from backend_logic.runtime.config.decode.run import run as decode_config
from backend_logic.runtime.config.defaults.run import run as default_config
from backend_logic.runtime.config.providers.contracts import ProviderId, ProviderSettings
from backend_logic.runtime.providers.contracts import Registry, RegistryError
from backend_logic.runtime.providers.register.contracts import Input as RegisterInput
from backend_logic.runtime.providers.register.pipeline import Pipe as RegisterPipe
from backend_logic.runtime.providers.register.run import run as register
from backend_logic.runtime.providers.select.contracts import Input as SelectInput
from backend_logic.runtime.providers.select.pipeline import Pipe as SelectPipe
from backend_logic.runtime.providers.select.run import run as select
from backend_logic.storage.files import JsonValue


@dataclass(frozen=True)
class Guarded(Llama):
    identifier: ProviderId
    effects: list[str] = field(default_factory=list, compare=False)
    state: list[str] = field(default_factory=list, compare=False)

    @property
    def name(self) -> ProviderId:
        return self.identifier

    def forbidden(self) -> Never:
        self.effects.append("behavior")
        raise AssertionError("Registration and selection may only inspect identity")

    def default_document(self) -> JsonValue:
        self.forbidden()

    def admit_extension(
        self, document: Mapping[str, JsonValue], *, common: ProviderSettings
    ) -> Extension:
        self.forbidden()

    def validate_endpoint(self, api_base: str) -> None:
        self.forbidden()

    def prepare(self, initial: AdapterInput) -> PreparedRequest:
        self.forbidden()

    def verify(self, prepared: PreparedRequest, *, target: EffectiveTarget) -> None:
        self.forbidden()

    async def resolve(
        self,
        initial: TargetConfiguration,
        *,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Credentials:
        self.forbidden()

    def extract(self, envelope: Envelope) -> ExtractedResponse:
        self.forbidden()


def test_replace_in_place_append_and_select_exact_identity_without_behavior() -> None:
    first, middle, last = (Guarded(ProviderId(name)) for name in ("first", "middle", "last"))
    original = Registry((first, middle, last))
    replacement = Guarded(ProviderId("middle"))
    replaced = register(RegisterInput(original, replacement))
    assert replaced is not original
    assert replaced.entries[0] is first
    assert replaced.entries[1] is replacement
    assert replaced.entries[2] is last
    assert original.entries[1] is middle
    appended = Guarded(ProviderId("extra"))
    final = register(RegisterInput(replaced, appended))
    assert len(final.entries) == 4 and len(replaced.entries) == 3
    assert final.entries[-1] is appended
    assert select(SelectInput(ProviderId("middle"), final)) is replacement
    assert select(SelectInput(ProviderId("middle"), original)) is middle
    for resource in (first, middle, last, replacement, appended):
        assert resource.effects == []


def test_empty_registry_and_same_object_registration_still_return_new_snapshot() -> None:
    resource = Guarded(ProviderId("local"))
    empty = Registry(())
    first = register(RegisterInput(empty, resource))
    again = register(RegisterInput(first, resource))
    assert empty.entries == ()
    assert again is not first and first is not empty
    assert len(again.entries) == 1 and again.entries[0] is resource
    assert resource.effects == []


def test_exact_nonblank_spelling_is_not_trimmed_or_case_normalized() -> None:
    spaced = Guarded(ProviderId(" Local "))
    plain = Guarded(ProviderId("Local"))
    registry = register(RegisterInput(Registry((spaced,)), plain))
    assert len(registry.entries) == 2
    assert select(SelectInput(ProviderId(" Local "), registry)) is spaced
    assert select(SelectInput(ProviderId("Local"), registry)) is plain
    with pytest.raises(RegistryError):
        select(SelectInput(ProviderId("local"), registry))


def test_old_membership_is_rollback_not_a_deep_snapshot_of_provider_state() -> None:
    original = Guarded(ProviderId("shared"))
    before = Registry((original,))
    replacement = Guarded(ProviderId("shared"))
    after = register(RegisterInput(before, replacement))
    original.state.append("trusted provider mutation")
    assert select(SelectInput(original.name, before)) is original
    assert select(SelectInput(original.name, before)).name == "shared"
    assert original.state == ["trusted provider mutation"]
    assert after.entries[0] is replacement and replacement.state == []


@pytest.mark.parametrize("bad", [None, True, 17, 1.5, [], {}, "", " \n\t"])
def test_malformed_ids_fail_without_echoing_values_or_calling_provider(bad: JsonValue) -> None:
    malformed, good = Guarded(ProviderId("malformed")), Guarded(ProviderId("good"))
    # Deliberately corrupt a typed fixture at the external/runtime boundary; no cast.
    object.__setattr__(malformed, "identifier", bad)
    for current, added in ((Registry(()), malformed), (Registry((malformed,)), good)):
        with pytest.raises(RegistryError) as caught:
            register(RegisterInput(current, added))
        assert str(caught.value) == "Invalid provider registration or selection"
    with pytest.raises(RegistryError):
        select(SelectInput(good.name, Registry((good, malformed))))
    requested = SelectInput(good.name, Registry((good,)))
    object.__setattr__(requested, "name", bad)
    with pytest.raises(RegistryError):
        select(requested)
    assert good.effects == malformed.effects == []


def test_duplicate_membership_is_rejected_even_if_requested_entry_is_first() -> None:
    first, duplicate = Guarded(ProviderId("same")), Guarded(ProviderId("same"))
    registry = Registry((first, duplicate))
    with pytest.raises(RegistryError):
        select(SelectInput(first.name, registry))
    with pytest.raises(RegistryError):
        register(RegisterInput(registry, Guarded(ProviderId("new"))))
    assert registry.entries[0] is first and registry.entries[1] is duplicate
    assert first.effects == duplicate.effects == []


@pytest.mark.parametrize("empty", [True, False])
def test_selection_has_no_implicit_first_provider_or_builtin_fallback(empty: bool) -> None:
    resource = Guarded(ProviderId("other"))
    registry = Registry(()) if empty else Registry((resource,))
    with pytest.raises(RegistryError):
        select(SelectInput(ProviderId("llama_cpp"), registry))
    assert resource.effects == []


class BrokenIdentity(Guarded):
    @property
    def name(self) -> ProviderId:
        raise ValueError("private identity getter diagnostics")


def test_identity_getter_failure_has_fixed_error_without_cause_text() -> None:
    broken = BrokenIdentity(ProviderId("ignored"))
    with pytest.raises(RegistryError) as caught:
        register(RegisterInput(Registry(()), broken))
    assert str(caught.value) == "Invalid provider registration or selection"
    assert caught.value.__suppress_context__ is True
    with pytest.raises(RegistryError) as selected:
        select(SelectInput(ProviderId("ignored"), Registry((broken,))))
    assert str(selected.value) == str(caught.value)


def test_config_projection_uses_the_same_ready_objects_and_actual_config_codec() -> None:
    local, cloud, replacement = Llama(), DeepSeek(), DeepSeek()
    before = Registry((local, cloud))
    after = register(RegisterInput(before, replacement))
    specs = after.specifications()
    assert specs.entries[0] is local and specs.entries[1] is replacement
    configuration = decode_config(default_config(specs), registry=specs)
    assert configuration.active_provider == local.name
    assert configuration.providers[local.name].settings.model == ""
    assert configuration.providers[replacement.name].settings.model == "deepseek-v4-flash"
    assert select(SelectInput(replacement.name, after)) is replacement
    assert before.entries[1] is cloud


def test_stage_guards_require_validated_membership_and_do_not_select_by_default() -> None:
    registering, selecting = RegisterPipe(), SelectPipe()
    with pytest.raises(RuntimeError):
        registering.validate_identities()
    with pytest.raises(RuntimeError):
        registering.register()
    with pytest.raises(RuntimeError):
        registering.materialize()
    with pytest.raises(RuntimeError):
        selecting.validate_membership()
    with pytest.raises(RuntimeError):
        selecting.select()
    with pytest.raises(RuntimeError):
        selecting.materialize()
