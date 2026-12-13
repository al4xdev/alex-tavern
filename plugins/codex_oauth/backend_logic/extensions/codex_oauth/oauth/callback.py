"""The one loopback request a browser sends back after consent, parsed strictly."""

from urllib.parse import parse_qs, urlsplit


def parse(head: bytes, *, netloc: str) -> dict[str, str]:
    """`GET /auth/callback?...` over HTTP/1.1 to exactly `netloc`; ValueError otherwise.

    Duplicate parameters, absolute targets, fragments and a foreign or repeated Host are
    refused, so a callback can only consume the flow it was issued for.
    """
    if len(head) > 16384:
        raise ValueError("oversized callback")
    lines = head.decode("ascii").split("\r\n")
    method, target, protocol = lines[0].split(" ")
    parts = urlsplit(target)
    hosts = [
        line.split(":", 1)[1].strip() for line in lines[1:] if line.lower().startswith("host:")
    ]
    if (
        method != "GET"
        or protocol != "HTTP/1.1"
        or parts.path != "/auth/callback"
        or parts.scheme
        or parts.netloc
        or parts.fragment
        or hosts != [netloc]
    ):
        raise ValueError("invalid callback")
    query = parse_qs(parts.query, keep_blank_values=True, strict_parsing=True)
    if any(len(values) != 1 for values in query.values()):
        raise ValueError("duplicate parameter")
    return {key: values[0] for key, values in query.items()}
