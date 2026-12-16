"""Source-backed builtin config/target/static credential connections with no I/O."""

from copy import deepcopy
from dataclasses import replace

import httpx
import pytest
from test_builtin_provider_connections import Kind, fixture, initial

from backend_logic.llm.credentials.contracts import Credentials, ResolutionError
from backend_logic.llm.providers.deepseek.definition import Extension as DeepSeekExtension
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Extension as LlamaExtension
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.target.contracts import ApiBase
from backend_logic.llm.target.run import run as target
from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.decode.run import run as decode
from backend_logic.runtime.config.defaults.run import run as defaults
from backend_logic.runtime.config.providers.admit.contracts import Input as ProviderInput
from backend_logic.runtime.config.providers.admit.run import run as admit
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    Registry,
    Secret,
    SecretName,
)
from backend_logic.runtime.config.update.merge.contracts import Input as MergeInput
from backend_logic.runtime.config.update.merge.run import run as merge
from backend_logic.storage.files import JsonValue


def expected_defaults(kind: Kind) -> dict[str, JsonValue]:
    # Source adapters/deepseek28-40 and llama_cpp24-34, not derived from Provider.
    common: dict[str, JsonValue] = {
        "api_base": "https://api.deepseek.com"
        if kind == "deepseek"
        else "http://localhost:8888/v1",
        "model": "deepseek-v4-flash" if kind == "deepseek" else "",
        "context_max": 524288 if kind == "deepseek" else 98304,
        "max_tokens_narrator": 24576,
        "narrator_min_words": 150,
        "character_max_sentences": 3,
        "max_tokens_character": 12288,
        "summarizer_max_tokens": 2048,
        "llm_timeout_seconds": 60.0,
    }
    if kind == "deepseek":
        common.update({"api_key": "", "thinking_enabled": True})
    return common


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
def test_exact_defaults_and_detached_extension_snapshot(kind: Kind) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    document = provider.default_document()
    assert document == expected_defaults(kind) and isinstance(document, dict)
    record = admit(ProviderInput(provider.name, document), spec=provider)
    before = deepcopy(record.settings)
    document["model"] = "caller edit"
    assert provider.default_document() == expected_defaults(kind)
    assert record.settings == before
    extension = record.extension
    snapshot = extension.snapshot()
    assert snapshot is not extension
    assert snapshot.thinking_enabled is (kind == "deepseek")
    assert snapshot.encode_fields() == ({"thinking_enabled": True} if kind == "deepseek" else {})
    encoded = snapshot.encode_fields()
    encoded["unexpected"] = "caller edit"
    assert extension.encode_fields() == ({"thinking_enabled": True} if kind == "deepseek" else {})
    assert provider.model_required is (kind == "deepseek")
    assert provider.requires_secret_when_active is (kind == "deepseek")
    assert provider.secret_fields == ((SecretName("api_key"),) if kind == "deepseek" else ())
    if isinstance(provider, DeepSeek):
        assert provider.model_choices == ("deepseek-v4-flash", "deepseek-v4-pro")
        assert isinstance(extension, DeepSeekExtension)
    else:
        assert isinstance(extension, LlamaExtension)


@pytest.mark.parametrize("value", [False, 1, 1.0, "true", None])
def test_deepseek_config_thinking_requires_exact_true(value: JsonValue) -> None:
    provider = DeepSeek()
    document = expected_defaults("deepseek")
    document["thinking_enabled"] = value
    with pytest.raises(ConfigError) as failed:
        admit(ProviderInput(provider.name, document), spec=provider)
    assert failed.value.code == "invalid_extension" and failed.value.provider == provider.name
    assert str(failed.value) == "invalid_extension"


def test_deepseek_missing_thinking_is_not_defaulted_by_extension() -> None:
    provider = DeepSeek()
    document = expected_defaults("deepseek")
    del document["thinking_enabled"]
    with pytest.raises(ConfigError, match="^invalid_extension$"):
        admit(ProviderInput(provider.name, document), spec=provider)


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
def test_unowned_fields_are_ignored_and_common_model_is_preserved(kind: Kind) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    document = expected_defaults(kind)
    document.update({"model": "  outside-current-catalog  ", "opaque": {"unexpected": [1, 2]}})
    if kind == "llama_cpp":
        document.update({"thinking_enabled": True, "api_key": "ignored-secret"})
    before = deepcopy(document)
    record = admit(ProviderInput(provider.name, document), spec=provider)
    assert document == before
    assert record.settings.model == "outside-current-catalog"
    assert record.extension.thinking_enabled is (kind == "deepseek")
    assert "opaque" not in record.extension.encode_fields()
    if kind == "llama_cpp":
        assert record.secrets == {} and record.extension.encode_fields() == {}


def test_config_secret_activation_and_merge() -> None:
    """Actual config admission/merge only; public projection remains pending outside this scope."""
    registry = Registry((Llama(), DeepSeek()))
    document = defaults(registry)
    canonical = decode(document, registry=registry)
    assert canonical.active_provider == "llama_cpp"
    document["active_provider"] = "deepseek"
    with pytest.raises(ConfigError) as failed:
        decode(document, registry=registry)
    assert failed.value.code == "active_secret_required"
    providers = document["providers"]
    assert isinstance(providers, dict)
    deepseek = providers["deepseek"]
    assert isinstance(deepseek, dict)
    deepseek["api_key"] = " synthetic-key "
    canonical = decode(document, registry=registry)
    record = canonical.providers[ProviderId("deepseek")]
    assert record.secrets[SecretName("api_key")].value == "synthetic-key"
    submission = deepcopy(document)
    submitted_providers = submission["providers"]
    assert isinstance(submitted_providers, dict)
    submitted = submitted_providers["deepseek"]
    assert isinstance(submitted, dict)
    submitted["api_key"] = "  "
    submission["schema_version"] = 999
    merged = merge(MergeInput(canonical, submission), registry=registry)
    result = decode(merged, registry=registry)
    assert result.schema_version == 2
    assert (
        result.providers[ProviderId("deepseek")].secrets[SecretName("api_key")].value
        == "synthetic-key"
    )
    assert submitted["api_key"] == "  " and submission["schema_version"] == 999


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
def test_config_admission_rejects_empty_base_even_when_local_adapter_allows_it(kind: Kind) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    document = expected_defaults(kind)
    document["api_base"] = ""
    with pytest.raises(ConfigError) as failed:
        admit(ProviderInput(provider.name, document), spec=provider)
    assert failed.value.code == "invalid_provider"


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("key", ["", "synthetic-key"])
async def test_static_resolution_validates_effective_override_without_client_io(
    kind: Kind, key: str
) -> None:
    case = fixture(kind, "object", False)
    item = initial(case)
    configuration = target(item.target, policy=case.provider)
    if kind == "deepseek":
        configuration.secrets[SecretName("api_key")] = Secret(key)
    before = deepcopy(configuration)
    rejected = Credentials({"Authorization": "old-synthetic"}, ("old-synthetic",), True)

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("Static authorization must not perform HTTP")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(forbidden),
        headers={"X-Owner": "untouched"},
        cookies={"ambient": "owner-cookie"},
    ) as client:
        headers = httpx.Headers(client.headers)
        credentials = await case.provider.resolve(configuration, client=client, rejected=rejected)
        assert not client.is_closed and client.headers == headers
        assert client.cookies.get("ambient") == "owner-cookie"
        again = await case.provider.resolve(configuration, client=client, rejected=credentials)
    assert configuration == before and credentials == again
    assert credentials.refreshable is False
    assert credentials.headers == (
        {"Authorization": f"Bearer {key}"} if key and kind == "deepseek" else {}
    )
    assert credentials.sensitive_values == ((key,) if key and kind == "deepseek" else ())
    assert configuration.target.thinking_enabled is False
    assert configuration.configured_extension.thinking_enabled is (kind == "deepseek")
    assert configuration.target.model != item.target.defaults.provider.settings.model
    assert rejected.headers == {"Authorization": "old-synthetic"}


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("failure", ["provider", "endpoint"])
async def test_resolver_rejects_wrong_effective_authority_with_fixed_message(
    kind: Kind, failure: str
) -> None:
    case = fixture(kind, "object", False)
    configuration = target(initial(case).target, policy=case.provider)
    if failure == "provider":
        configuration.target = replace(configuration.target, provider=ProviderId("wrong"))
    else:
        # Configured settings remain valid: authorization must use the override.
        configuration.target = replace(
            configuration.target, api_base=ApiBase("https://outside.invalid")
        )

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("Rejected target must not enter HTTP")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(ResolutionError, match="^Provider credential resolution failed$"):
            await case.provider.resolve(configuration, client=client, rejected=None)


async def test_deepseek_requires_admitted_api_key_entry_not_an_implicit_empty_default() -> None:
    case = fixture("deepseek", "object", False)
    configuration = target(initial(case).target, policy=case.provider)
    configuration.secrets.clear()

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("Missing admitted key must not enter HTTP")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(ResolutionError, match="^Provider credential resolution failed$"):
            await case.provider.resolve(configuration, client=client, rejected=None)
