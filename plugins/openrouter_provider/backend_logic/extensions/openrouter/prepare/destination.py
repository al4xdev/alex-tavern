def completion_url(api_base: str) -> str:
    """Source rule: a base without a trailing `/v1` is the site root, so `/api/v1` is added."""
    base = api_base.rstrip("/")
    if not base.endswith("/v1"):
        base = f"{base}/api/v1"
    return f"{base}/chat/completions"
