"""Talking to Sprites.

- The Desk drives the Front desk through the Sprites API, reached through a Custom API
  connector (base https://api.sprites.dev, Bearer token held by Fly). The connector's
  path rules allow only exec and checkpoint restore on the Front desk Sprite, so even
  the Desk holds no Fly token.
- keep_awake() holds this Sprite awake while it works, using the local management
  socket (no token needed; it only works from inside the Sprite).
"""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from urllib.parse import urlencode

import httpx

from .gateway import Gateway
from .schema import FrontdeskResult, Job

FRONTDESK = os.environ.get("PLUSONE_FRONTDESK_SPRITE", "plusone-frontdesk")
CLEAN_CHECKPOINT = os.environ.get("PLUSONE_FRONTDESK_CHECKPOINT", "clean")
SOCK = "/.sprite/api.sock"


class FrontdeskError(Exception):
    pass


def run_frontdesk(gw: Gateway, base: str, job: Job, workdir: str = "/home/sprite/plus-one") -> tuple[FrontdeskResult, list[dict]]:
    """Exec the Front desk once, with the Job on stdin; return the typed result and its gateway calls."""
    q = urlencode([("cmd", "sh"), ("cmd", "-c"),
                   ("cmd", "set -a; . ./.env; set +a; exec python3 -m plusone.frontdesk"),
                   ("stdin", "true"), ("dir", workdir)])
    r = gw.call(base, "POST", f"/v1/sprites/{FRONTDESK}/exec?{q}", note="exec frontdesk",
                content=job.model_dump_json().encode(), headers={"Content-Type": "application/octet-stream"})
    text = r.text
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("PLUSONE_CALLS "):
            calls = json.loads(line[len("PLUSONE_CALLS "):])
            break
    else:
        calls = []
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("PLUSONE_RESULT "):
            return FrontdeskResult.model_validate_json(line[len("PLUSONE_RESULT "):]), calls
    raise FrontdeskError(f"no result from Front desk (HTTP {r.status_code}): {text[-300:]}")


def restore_frontdesk(gw: Gateway, base: str, checkpoint: str = CLEAN_CHECKPOINT) -> bool:
    """Wipe whatever the last email planted: restore the Front desk to its clean checkpoint."""
    r = gw.call(base, "POST", f"/v1/sprites/{FRONTDESK}/checkpoints/{checkpoint}/restore",
                note="restore frontdesk")
    return r.status_code < 300


def frontdesk_state(gw: Gateway, base: str) -> str:
    try:
        r = gw.call(base, "GET", f"/v1/sprites/{FRONTDESK}", note="frontdesk state")
        return str(r.json().get("status", "unknown"))
    except Exception:
        return "unknown"


@contextmanager
def keep_awake(name: str = "plusone-work", expire: str = "10m"):
    """Hold this Sprite awake (Tasks API on the local management socket). No-op off a Sprite."""
    if not os.path.exists(SOCK):
        yield
        return
    transport = httpx.HTTPTransport(uds=SOCK)
    with httpx.Client(transport=transport, base_url="http://sprite", timeout=10) as c:
        try:
            c.post("/v1/tasks", json={"name": name, "expire": expire})
        except httpx.HTTPError:
            pass
        try:
            yield
        finally:
            try:
                c.delete(f"/v1/tasks/{name}")
            except httpx.HTTPError:
                pass
