"""Every outside call goes through the Fly.io Sprites gateway.

The Sprite never holds a key. It calls https://api.sprites.dev/v1/gateway/<provider>/<id>/...
and Fly checks this Sprite's identity and the connector's path rules, then adds the key.
A path the connector does not allow comes back as 403 from Fly, and we record it.

We record method, path, status and timing for the live board. Never bodies.
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Callable

import httpx

from .config import CONNECTOR_LABELS, GATEWAY_ROOT


@dataclass
class CallRecord:
    ts: float
    role: str
    provider: str
    method: str
    path: str
    status: int
    ms: int
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class Blocked(Exception):
    """Fly's gateway refused the call (403): the connector does not allow this path."""

    def __init__(self, provider: str, path: str, body: str):
        super().__init__(f"{provider} {path} blocked by gateway")
        self.provider, self.path, self.body = provider, path, body


def provider_of(base: str) -> str:
    label = CONNECTOR_LABELS.get(base.rstrip("/"))
    if label:
        return label
    parts = base.split("/gateway/", 1)
    return parts[1].split("/", 1)[0] if len(parts) == 2 else "direct"


class Gateway:
    def __init__(
        self,
        role: str = "desk",
        transport: httpx.BaseTransport | None = None,
        recorder: Callable[[CallRecord], None] | None = None,
        timeout: float = 110.0,  # Fly's gateway allows 120 s per call
    ):
        self.role = role
        # An injected transport (tests, the eval guard) must see every request, so proxy env
        # vars are ignored then. Without one, keep the Sprite's own network settings.
        self.client = httpx.Client(transport=transport, timeout=timeout, trust_env=transport is None)
        self.recent: deque[CallRecord] = deque(maxlen=500)
        self.recorder = recorder

    def call(self, base: str, method: str, path: str, *, note: str = "", **kw) -> httpx.Response:
        if not base:
            raise RuntimeError(f"connector for {note or path} is not configured")
        url = base.rstrip("/") + path
        t0 = time.monotonic()
        try:
            r = self.client.request(method, url, **kw)
            status = r.status_code
        except httpx.HTTPError:
            status = 599
            raise
        finally:
            rec = CallRecord(time.time(), self.role, provider_of(base), method, path,
                             status, int((time.monotonic() - t0) * 1000), note)
            self.recent.append(rec)
            if self.recorder:
                self.recorder(rec)
        if status == 403:
            raise Blocked(provider_of(base), path, r.text[:300])
        return r


def discover(gw: Gateway) -> list[dict]:
    """Ask Fly which connectors this Sprite may use (the agent discovers its own tools)."""
    r = gw.call(GATEWAY_ROOT, "GET", "/list", note="discover")
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, list) else data.get("connectors", data.get("data", []))
