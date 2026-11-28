"""The Desk's web server: the public live board, the try-it doors and the webhooks.

Run on the Desk Sprite as a service on port 8080 (the Sprite URL wakes it).
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import defaultdict, deque

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import Connectors, OwnerRules
from .desk import Desk
from .sprites import frontdesk_state
from .store import Store

log = logging.getLogger("plusone.web")

WEB_DIR = os.path.join(os.path.dirname(__file__), "..", "web")
TG_SECRET = os.environ.get("PLUSONE_TELEGRAM_SECRET", "")

app = FastAPI(title="Plus One", docs_url=None, redoc_url=None)
store = Store()
desk = Desk(store, Connectors.from_env(), OwnerRules.from_env())

_hits: dict[str, deque] = defaultdict(deque)
_fd_state = {"v": "unknown", "t": 0.0}


def limited(key: str, per_min: int) -> int:
    """Return seconds to wait, or 0. Simple sliding window per key."""
    now, q = time.time(), _hits[key]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= per_min:
        return int(60 - (now - q[0])) + 1
    q.append(now)
    return 0


def _ip(req: Request) -> str:
    # The rightmost X-Forwarded-For entry is the one Fly's proxy added; leftmost ones are
    # whatever the client typed. The shared per-minute cap still applies either way.
    # Fly-Client-IP is set by Fly's proxy itself, so it comes first.
    fly = req.headers.get("fly-client-ip", "").strip()
    if fly:
        return fly
    fwd = [x.strip() for x in req.headers.get("x-forwarded-for", "").split(",") if x.strip()]
    return fwd[-1] if fwd else (req.client.host if req.client else "?")


async def json_body(req: Request) -> dict | None:
    try:
        body = await req.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/state")
def state():
    if time.time() - _fd_state["t"] > 20 and desk.conn.sprites_api:
        _fd_state.update(v=frontdesk_state(desk.gw, desk.conn.sprites_api), t=time.time())
    return desk.state(_fd_state["v"])


def not_ready() -> JSONResponse:
    return JSONResponse({"error": "not_ready", "missing": desk.missing(),
                         "message": "Plus One is still being connected; try again soon."}, status_code=503)


@app.post("/try/attack")
async def try_attack(req: Request):
    wait = limited("attack:" + _ip(req), 4) or limited("attack:all", 30)
    if wait:
        return JSONResponse({"error": "slow down", "retry_after_s": wait}, status_code=429)
    body = await json_body(req)
    if body is None:
        return JSONResponse({"error": "send a JSON object"}, status_code=400)
    text = str(body.get("text", "")).strip()
    if not text:
        return JSONResponse({"error": "write something first"}, status_code=400)
    if desk.missing():
        return not_ready()
    try:
        return desk.try_attack(text)
    except Exception as e:  # a connector failed mid-way; say so instead of a bare 500
        log.exception("try/attack failed")
        return JSONResponse({"error": "failed", "detail": type(e).__name__}, status_code=502)


@app.post("/try/meet")
async def try_meet(req: Request):
    wait = limited("meet:" + _ip(req), 2) or limited("meet:all", 20)
    if wait:
        return JSONResponse({"error": "slow down", "retry_after_s": wait}, status_code=429)
    body = await json_body(req)
    if body is None:
        return JSONResponse({"error": "send a JSON object"}, status_code=400)
    if desk.missing():  # their reply would reach a pipeline that can't answer
        return not_ready()
    try:
        msg = desk.try_meet(str(body.get("email", "")), str(body.get("note", "")))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception as e:
        log.exception("try/meet failed")
        return JSONResponse({"error": "failed", "detail": type(e).__name__}, status_code=502)
    return {"ok": True, "message": msg}


@app.post("/hooks/composio")
async def composio_hook(req: Request):
    # We never trust this body beyond a thread id and addresses: the Front desk re-reads
    # the thread from the mailbox through the gateway. So a forged hook can't inject text.
    if limited("hook", 60):
        return JSONResponse({"error": "slow down"}, status_code=429)
    body = await json_body(req)
    if body is None:
        return JSONResponse({"error": "send a JSON object"}, status_code=400)
    return {"status": desk.on_mail(body)}


@app.post("/hooks/telegram")
async def telegram_hook(req: Request):
    if TG_SECRET and req.headers.get("x-telegram-bot-api-secret-token") != TG_SECRET:
        return JSONResponse({"error": "no"}, status_code=403)
    upd = await json_body(req)
    if upd is None:
        return JSONResponse({"error": "send a JSON object"}, status_code=400)
    cb = upd.get("callback_query")
    if cb:  # an approval button; the nonce is the proof
        data = str(cb.get("data", ""))
        verdict, _, nonce = data.partition(":")
        reply = desk.on_approval(nonce, verdict == "ok")
        desk.tg.answer(cb.get("id", ""), reply)
        msg = cb.get("message") or {}
        if msg.get("message_id"):
            desk.tg.edit(msg["message_id"], (msg.get("text") or "") + f"\n\n→ {reply}")
        return {"ok": True}
    m = upd.get("message") or {}
    if not desk.tg.chat or str((m.get("chat") or {}).get("id", "")) != desk.tg.chat:
        return {"ok": True}  # only the owner talks to Plus One this way

    def work():
        text = m.get("text")
        if not text and m.get("voice"):
            audio = desk.tg.download(m["voice"]["file_id"])
            text, _lang = desk.dg.listen(audio)
            desk.tg.send(f"Heard: “{text}”")
        if text:
            answer = desk.owner_message(text)
            desk.tg.send(answer)
            if m.get("voice") and desk.conn.deepgram:
                desk.tg.voice(desk.dg.speak(answer))
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(os.path.join(WEB_DIR, "index.html"))


if os.path.isdir(WEB_DIR):
    app.mount("/", StaticFiles(directory=WEB_DIR), name="web")
