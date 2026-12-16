from typing import Self

from backend_logic.runtime.config.active.request import run as copying

from .container import Container
from .contracts import EffectiveTarget, EndpointPolicy, Input, TargetConfiguration, TargetError


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def snapshot_defaults(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("effective target requires input")
        self.container.snapshot = copying.run(self.container.input.defaults)
        return self

    def validate_endpoint(self, *, policy: EndpointPolicy) -> Self:
        if self.container.input is None or self.container.snapshot is None:
            raise RuntimeError("target policy requires private snapshot")
        if policy.name != self.container.snapshot.provider.name:
            raise TargetError("provider_mismatch")
        try:
            policy.validate_endpoint(self.container.input.api_base)
        except Exception:
            raise TargetError("endpoint_rejected") from None
        self.container.endpoint_admitted = True
        return self

    def bind_effective_target(self) -> Self:
        """Require endpoint admission; bind explicit model/api_base/thinking from Input.

        Do not fall back on truthiness: empty model may be legal for a local adapter.
        Update copied common model/api_base to match target. Preserve application,
        secrets, other common fields and configured extension without mutating Input.
        Effective thinking is explicit on target, never confused with stored policy.
        No credentials, entitlement/catalog lookup, payload adaptation or dispatch.
        """
        initial, snapshot = self.container.input, self.container.snapshot
        if initial is None or snapshot is None or self.container.endpoint_admitted is not True:
            raise RuntimeError("target binding requires input, snapshot and admitted endpoint")
        snapshot.provider.settings.model = initial.model
        snapshot.provider.settings.api_base = initial.api_base
        self.container.bound = TargetConfiguration(
            target=EffectiveTarget(
                provider=snapshot.provider.name,
                model=initial.model,
                api_base=initial.api_base,
                thinking_enabled=initial.thinking_enabled,
            ),
            application=snapshot.application,
            settings=snapshot.provider.settings,
            secrets=snapshot.provider.secrets,
            configured_extension=snapshot.provider.extension,
        )
        return self

    def materialize(self) -> TargetConfiguration:
        """Require bound target, admitted endpoint and matching private common fields.

        Inconsistency fails inconsistent_target. This result is NOT an authorized
        generation request: prepared/replay payload consistency remains a later gate.
        """
        bound = self.container.bound
        if bound is None or self.container.endpoint_admitted is not True:
            raise RuntimeError("target result requires bound target and admitted endpoint")
        if (
            bound.settings.model != bound.target.model
            or bound.settings.api_base != bound.target.api_base
        ):
            raise TargetError("inconsistent_target")
        return bound
