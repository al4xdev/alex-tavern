"""Pure endpoint admission through actual runs, including source-policy divergences."""

import pytest

from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.endpoint.contracts import Cloud, EndpointError, Input, Local
from backend_logic.llm.providers.endpoint.pipeline import Pipe
from backend_logic.llm.providers.endpoint.run import run
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.target.contracts import ApiBase
from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.providers.admit.contracts import Input as ConfigInput
from backend_logic.runtime.config.providers.admit.run import run as admit_config


@pytest.mark.parametrize(
    "base",
    [
        "https://api.deepseek.com",
        "HTTPS://API.DEEPSEEK.COM/v1",
        "https://api.deepseek.com:443/v1/",
        "https://api.deepseek.com:8443/alternate/completions",
        "https://api.deepseek.com:65535/path%20segment",
        "https://api.deepseek.com/path%3Fnot-a-query%23not-a-fragment",
    ],
)
def test_cloud_concrete_provider_accepts_exact_host_and_preserves_target(base: str) -> None:
    initial = Input(ApiBase(base), Cloud(("API.DEEPSEEK.COM",)))
    pipe = Pipe.get(initial).parse_url().admit_host()
    pipe.materialize()
    assert initial.api_base == base
    assert pipe.container.relative is False
    assert pipe.container.parsed is not None
    assert pipe.container.admitted is True
    DeepSeek().validate_endpoint(base)


@pytest.mark.parametrize(
    "base",
    [
        "",
        "http://api.deepseek.com",
        "https://evil.example",
        "https://api.deepseek.com.evil.example",
        "https://sub.api.deepseek.com",
        "https://api.deepseek.com.",
        "https://api-deepseek.com",
    ],
)
def test_cloud_has_no_fallback_or_suffix_allowlist(base: str) -> None:
    with pytest.raises(EndpointError, match="^Provider endpoint rejected$"):
        DeepSeek().validate_endpoint(base)


@pytest.mark.parametrize(
    "base",
    [
        "http://localhost:8888/v1",
        "https://LOCALHOST:443/a/b",
        "http://llama:8080/v1",
        "http://llama_cpp/v1",
        "http://model.local",
        "http://model.lan:8000",
        "http://host.docker.internal/v1",
        "http://model.home.arpa",
        "http://127.0.0.1",
        "http://127.1.2.3:8080",
        "http://10.1.2.3/v1",
        "http://172.16.0.1",
        "http://192.168.1.2",
        "http://169.254.1.1",
        "http://0.0.0.0",
        "http://[::]",
        "http://[::1]:8888/v1",
        "https://[fd00::1234]/v1",
        "http://[fe80::1]:8080",
        "http://[::ffff:192.168.1.2]/v1",
        # ipaddress.is_private is deliberately broader than RFC1918.
        "http://192.0.2.1",
    ],
)
def test_local_concrete_provider_uses_lexical_local_policy(base: str) -> None:
    Llama().validate_endpoint(base)


@pytest.mark.parametrize(
    "base",
    [
        "http://8.8.8.8",
        "http://100.64.0.1",
        "http://public.example",
        "http://model.local.evil.example",
        "http://[2606:4700:4700::1111]",
        "http://[::ffff:8.8.8.8]",
        "http://outside。invalid",
        "http://outside．invalid",
        "http://outside｡invalid",
    ],
)
def test_local_rejects_public_ip_and_idna_multilabel_hosts(base: str) -> None:
    with pytest.raises(EndpointError, match="^Provider endpoint rejected$"):
        Llama().validate_endpoint(base)


@pytest.mark.parametrize(
    "base",
    [
        " http://localhost",
        "http://localhost ",
        "http://local\thost",
        "http://localhost/\npath",
        "http://localhost/\rpath",
        "http://localhost/a b",
        "http://localhost/\x00path",
        "http://localhost/\x7fpath",
        "http://localhost/\x80path",
        "http://localhost/\u00a0path",
        "http://localhost?",
        "http://localhost?q=secret",
        "http://localhost#",
        "http://localhost/#fragment",
        "http://user@localhost",
        "http://user:secret@localhost",
        "http://@localhost",
        "http://localhost:",
        "http://localhost:port",
        "http://localhost:-1",
        "http://localhost:65536",
        "http://localhost:１２３",
        "http://[::1]:",
        "http://[::1]:65536",
        "http://[::1]junk",
        "http://[::1]junk:80",
        "http://[::1",
        "http://::1",
        "http://[127.0.0.1]",
        "http://[v1.local]",
        "http://",
        "http:///localhost",
        "//localhost/v1",
        "/v1",
        "localhost",
        "file://localhost/v1",
        "ftp://localhost",
        "http://local\\host",
        "http://local%68ost",
        "http://.local",
        "http://host..local",
    ],
)
def test_ambiguous_or_malformed_url_fails_with_fixed_error(base: str) -> None:
    initial = Input(ApiBase(base), Local())
    pipe = Pipe.get(initial)
    with pytest.raises(EndpointError) as caught:
        pipe.parse_url().admit_host().materialize()
    assert str(caught.value) == "Provider endpoint rejected"
    assert base not in str(caught.value)
    assert pipe.container.admitted is False
    assert initial.api_base == base


def test_exact_empty_is_explicit_relative_not_a_default_base() -> None:
    initial = Input(ApiBase(""), Local())
    pipe = Pipe.get(initial).parse_url()
    assert pipe.container.relative is True
    assert pipe.container.parsed is None
    assert pipe.container.admitted is False
    pipe.admit_host().materialize()
    assert pipe.container.admitted is True
    Llama().validate_endpoint("")
    with pytest.raises(EndpointError):
        run(Input(ApiBase(" "), Local()))
    with pytest.raises(EndpointError):
        run(Input(ApiBase(""), Cloud(("api.deepseek.com",))))


def test_config_common_admission_still_rejects_empty_before_extension() -> None:
    provider = Llama()
    with pytest.raises(ConfigError) as caught:
        admit_config(ConfigInput(provider.name, {"api_base": "", "model": ""}), spec=provider)
    assert caught.value.code == "invalid_provider"


def test_cloud_allowlist_is_explicit_and_empty_allowlist_denies() -> None:
    run(Input(ApiBase("https://LOCALHOST:8443/v1"), Cloud(("localhost",))))
    with pytest.raises(EndpointError):
        run(Input(ApiBase("https://api.deepseek.com"), Cloud(())))
    run(Input(ApiBase("https://0.0.0.0"), Cloud(("0.0.0.0",))))


@pytest.mark.parametrize("host", ["outside。invalid", "outside．invalid", "outside｡invalid"])
def test_idna_policy_checks_transport_hostname_without_rewriting_input(host: str) -> None:
    initial = Input(ApiBase(f"http://{host}/v1"), Local())
    pipe = Pipe.get(initial).parse_url()
    assert pipe.container.transport_host == "outside.invalid"
    assert pipe.container.parsed is not None
    assert pipe.container.parsed.hostname == host
    with pytest.raises(EndpointError):
        pipe.admit_host()
    assert initial.api_base == f"http://{host}/v1"


@pytest.mark.parametrize("host", ["münchen", "münchen.local", "münchen。local", "münchen．local"])
def test_unicode_local_names_remain_legal_when_effective_host_is_local(host: str) -> None:
    Llama().validate_endpoint(f"http://{host}/v1")


@pytest.mark.parametrize("host", ["api。deepseek.com", "api.deepseek．com", "api.deepseek｡com"])
def test_cloud_does_not_expand_original_allowlist_through_idna(host: str) -> None:
    with pytest.raises(EndpointError):
        DeepSeek().validate_endpoint(f"https://{host}/v1")


@pytest.mark.parametrize("host", ["fe80::1%eth0", "fe80::1%25eth0"])
def test_scoped_ipv6_uses_parser_and_stdlib_address_policy(host: str) -> None:
    Llama().validate_endpoint(f"http://[{host}]:8080/v1")


def test_stage_guards_do_not_materialize_unadmitted_endpoints() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError):
        pipe.parse_url()
    with pytest.raises(RuntimeError):
        pipe.admit_host()
    with pytest.raises(RuntimeError):
        pipe.materialize()
    parsed = Pipe.get(Input(ApiBase("http://public.example"), Local())).parse_url()
    with pytest.raises(EndpointError):
        parsed.admit_host()
    assert parsed.container.relative is False
    assert parsed.container.admitted is False
    with pytest.raises(RuntimeError):
        parsed.materialize()
