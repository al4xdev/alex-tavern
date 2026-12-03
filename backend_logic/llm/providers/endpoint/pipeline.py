from ipaddress import IPv4Address, ip_address
from socket import inet_aton
from typing import Self
from urllib.parse import urlsplit

import httpx

from .container import Container
from .contracts import Cloud, EndpointError, Input, Local


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def parse_url(self) -> Self:
        """Parse HTTP(S) URI or explicit empty local-relative case without DNS/I/O.

        Reject userinfo, query, fragment, malformed ports/authority and control/space
        ambiguity with fixed EndpointError. Unlike source, credentials cannot enter
        public config/evidence through a URL, nor move completion path into its query.
        Set parsed/transport_host/relative; do not mutate the effective target.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Endpoint parsing requires input")
        value = initial.api_base
        if value == "":
            if not isinstance(initial.policy, Local):
                raise EndpointError()
            self.container.relative = True
            return self
        # urlsplit silently strips some whitespace/control characters. Reject them
        # before parsing so the admitted target is the exact supplied string.
        if any(char.isspace() or ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
            raise EndpointError()
        if "?" in value or "#" in value:
            raise EndpointError()
        try:
            parsed = urlsplit(value)
            host = parsed.hostname
            if (
                parsed.scheme not in ("http", "https")
                or not host
                or not parsed.netloc
                or parsed.username is not None
                or parsed.password is not None
            ):
                raise EndpointError()
            authority = parsed.netloc
            if authority.startswith("["):
                closing = authority.index("]")
                suffix = authority[closing + 1 :]
                # urlsplit accepts trailing text after a bracketed host. It is not
                # an admitted authority, even when hostname itself looks private.
                if suffix and (
                    not suffix.startswith(":")
                    or not suffix[1:].isascii()
                    or not suffix[1:].isdigit()
                ):
                    raise EndpointError()
                address = ip_address(host)
                if address.version != 6:
                    raise EndpointError()
            else:
                if authority.count(":") > 1:
                    raise EndpointError()
                if ":" in authority:
                    port = authority.rsplit(":", 1)[1]
                    if not port.isascii() or not port.isdigit():
                        raise EndpointError()
                if "%" in host or "\\" in host:
                    raise EndpointError()
            # Accessing .port is necessary: urlsplit alone accepts invalid ranges.
            _ = parsed.port
            # Admission must see the same IDNA hostname as transport. Unicode dots
            # must not turn a public multi-label host into a local single-label name.
            transport_host = httpx.URL(value).raw_host.decode("ascii", errors="strict")
            if not transport_host or any(
                not label for label in transport_host.removesuffix(".").split(".")
            ):
                raise EndpointError()
        except ValueError, httpx.InvalidURL:
            raise EndpointError() from None
        self.container.parsed = parsed
        self.container.transport_host = transport_host
        self.container.relative = False
        return self

    def admit_host(self) -> Self:
        """Cloud requires HTTPS and exact case-insensitive allowlist hostname.

        Local allows empty, loopback/private IPs, localhost, single-label hostnames and
        .local/.lan/.internal/.home.arpa. Parse IP BEFORE single-label name: public IPv6
        must not exploit the original no-dot shortcut. This lexical policy does not
        prove DNS routing, client-relative base authorization or resource coherence.
        Set admitted only after success; fixed EndpointError, no private URL in errors.
        """
        initial = self.container.input
        if initial is None or self.container.relative is None:
            raise RuntimeError("Endpoint policy requires parsed input")
        if self.container.relative:
            if not isinstance(initial.policy, Local) or initial.api_base != "":
                raise EndpointError()
        else:
            parsed = self.container.parsed
            host = self.container.transport_host
            if parsed is None or parsed.hostname is None or host is None:
                raise RuntimeError("Endpoint policy requires parsed authority")
            try:
                address = ip_address(host)
            except ValueError:
                address = None
                # libc also accepts single-number IPv4 in decimal, octal or hex.
                # These are address literals, not local DNS names; inet_aton parses
                # without DNS or sockets. Keep private aliases, reject public ones.
                numeric = host.isdecimal() or (
                    host.lower().startswith("0x")
                    and len(host) > 2
                    and all(char in "0123456789abcdefABCDEF" for char in host[2:])
                )
                if numeric:
                    try:
                        address = IPv4Address(inet_aton(host))
                    except OSError:
                        raise EndpointError() from None
            if isinstance(initial.policy, Cloud):
                allowed_hosts = {allowed.lower() for allowed in initial.policy.allowed_hosts}
                if (
                    parsed.scheme != "https"
                    or host.lower() not in allowed_hosts
                    or parsed.hostname.lower() not in allowed_hosts
                ):
                    raise EndpointError()
            elif isinstance(initial.policy, Local):
                if address is not None:
                    if not (address.is_loopback or address.is_private):
                        raise EndpointError()
                elif not (
                    host == "localhost"
                    or "." not in host
                    or host.endswith((".local", ".lan", ".internal", ".home.arpa"))
                ):
                    raise EndpointError()
            else:
                raise EndpointError()
        self.container.admitted = True
        return self

    def materialize(self) -> None:
        if not self.container.admitted:
            raise RuntimeError("Endpoint admission requires completed policy")
