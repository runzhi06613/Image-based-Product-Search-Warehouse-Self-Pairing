"""Opt-in configuration for user-owned, protocol-compatible model endpoints."""
from dataclasses import dataclass
import os
from urllib.parse import urlsplit


@dataclass(frozen=True, repr=False)
class Provider:
    endpoint: str
    key: str
    model: str


def load(purpose):
    prefix = f"CATALOG_{purpose}_API"
    endpoint = os.environ.get(prefix + "_URL", "").strip()
    key = os.environ.get(prefix + "_KEY", "").strip()
    model = os.environ.get(f"CATALOG_{purpose}_MODEL", "").strip()
    if not (endpoint and key and model):
        return None
    try:
        url = urlsplit(endpoint)
        secure = url.scheme == "https" or (
            url.scheme == "http" and url.hostname in {"127.0.0.1", "::1", "localhost"}
        )
        if not secure or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError
        _ = url.port
    except ValueError:
        raise ValueError(f"{prefix}_URL must be an HTTPS endpoint or a local HTTP endpoint.") from None
    return Provider(endpoint, key, model)
