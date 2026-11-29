"""Talking to Sprites.

- The Desk drives the Front desk through the Sprites API. Fly's gateway refuses connectors
  whose base URL is the Sprites API itself ("blocked: base URL targets the Sprites API
  itself"), so the Desk holds one Sprites token scoped by name prefix to the Front desk
  (PLUSONE_SPRITES_TOKEN). The Front desk, which reads strangers' email, holds no token.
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
CLEAN_CHECKPOINT = os.environ.get("PLUSONE_FRONTDESK_CHECKPOINT", "")
SOCK = "/.sprite/api.sock"


DIRECT = "https://api.sprites.dev"


def _auth(base: str, headers: dict | None = None) -> dict:
    """Bearer header when calling the Sprites API directly (not through the gateway)."""
    h = dict(headers or {})
    if base.rstrip("/") == DIRECT:
        tok = os.environ.get("PLUSONE_SPRITES_TOKEN", "")
        if tok:
            h["Authorization"] = f"Bearer {tok}"
    return h


class FrontdeskError(Exception):
    pass


def demux(raw: bytes) -> tuple[str, str, int | None]:
    """Split an exec response body into (stdout, stderr, exit code).

    The HTTP exec endpoint streams chunks, each starting with one byte: 1 = stdout,
    2 = stderr, 3 = exit (the next byte is the code). There is no length prefix, so a
    long line can arrive split across chunks; this joins them back. Our output is JSON
    and plain text, which never contains those control bytes. A body that does not
    start with a marker is returned as plain stdout."""
    if not raw or raw[0] not in (1, 2, 3):
        return raw.decode("utf-8", "replace"), "", None
    out, err, code = bytearray(), bytearray(), None
    cur: bytearray | None = None
    i, n = 0, len(raw)
    while i < n:
        b = raw[i]
        if b == 1 or b == 2:
            cur = out if b == 1 else err
            i += 1
        elif b == 3:
            code = raw[i + 1] if i + 1 < n else None
            cur = None
            i += 2
        else:
            if cur is not None:
                cur.append(b)
            i += 1
    return out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), code


def run_frontdesk(gw: Gateway, base: str, job: Job, workdir: str = "/home/sprite/plus-one") -> tuple[FrontdeskResult, list[dict]]:
    """Exec the Front desk once, with the Job on stdin; return the typed result and its gateway calls."""
    q = urlencode([("cmd", "sh"), ("cmd", "-c"),
                   ("cmd", "set -a; . ./.env; set +a; exec python3 -m plusone.frontdesk"),
                   ("stdin", "true"), ("dir", workdir)])
    r = gw.call(base, "POST", f"/v1/sprites/{FRONTDESK}/exec?{q}", note="exec frontdesk",
                content=job.model_dump_json().encode(),
                headers=_auth(base, {"Content-Type": "application/octet-stream"}))
    text, err, code = demux(r.content)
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
    why = [ln for ln in (text + "\n" + (err or "")).splitlines() if ln.startswith("model call failed")]
    raise FrontdeskError(f"no result from Front desk (HTTP {r.status_code}, exit {code}): "
                         + (why[-1][:500] + " | " if why else "") + f"{(err or text)[-300:]}")


def restore_frontdesk(gw: Gateway, base: str, checkpoint: str = CLEAN_CHECKPOINT) -> bool:
    """Wipe whatever the last email planted: restore the Front desk to its clean checkpoint.
    Never "v1": that is the empty Sprite's automatic checkpoint and would wipe the code."""
    if not checkpoint or checkpoint == "v1":
        return False
    r = gw.call(base, "POST", f"/v1/sprites/{FRONTDESK}/checkpoints/{checkpoint}/restore",
                note="restore frontdesk", headers=_auth(base))
    # The API streams NDJSON progress lines; a failure can arrive as an "error" line under a 200.
    return r.status_code < 300 and '"type":"error"' not in r.text.replace(" ", "")


def frontdesk_state(gw: Gateway, base: str) -> str:
    try:
        r = gw.call(base, "GET", f"/v1/sprites/{FRONTDESK}", note="frontdesk state", headers=_auth(base))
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
