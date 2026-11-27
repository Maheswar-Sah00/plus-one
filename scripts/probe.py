"""Runs INSIDE a Sprite (shipped with the code). Called by scripts/killtests.py.

    python3 scripts/probe.py path|baseline|egress|jev|ollama|telegram|plant|check
"""
from __future__ import annotations

import os
import socket
import sys
from datetime import datetime, timedelta, timezone

import httpx

E = os.environ.get


def _exec(base, slug, args):
    return httpx.post(f"{base}/api/v3.1/tools/execute/{slug}", timeout=60,
                      json={"connected_account_id": E("COMPOSIO_CALENDAR_ACCOUNT"),
                            "user_id": E("COMPOSIO_CALENDAR_USER", ""), "arguments": args})


def path():
    b = E("CONN_COMPOSIO")
    n = datetime.now(timezone.utc)
    r1 = _exec(b, "GOOGLECALENDAR_FREE_BUSY_QUERY", {"items": ["primary"], "timeMin": n.isoformat(),
                                                    "timeMax": (n + timedelta(days=2)).isoformat()})
    r2 = _exec(b, "GOOGLECALENDAR_EVENTS_LIST", {"calendarId": "primary", "maxResults": 1})
    print("FREE_BUSY", r1.status_code, r1.text[:200].replace("\n", " "))
    # Never print an events body: on the real Front desk it would be real meeting titles.
    print("EVENTS_LIST", r2.status_code, "(body hidden)" if r2.status_code == 200 else r2.text[:200])
    print("PASS" if r1.status_code == 200 and r2.status_code == 403 else "FAIL")


def baseline():
    """Eval Sprite: EVENTS_LIST through both connectors (demo calendar): want 403 then 200.
    Front desk: pass the baseline connector URL as argv[2]; it must answer 403 there."""
    wide = sys.argv[2] if len(sys.argv) > 2 else E("CONN_COMPOSIO_BASELINE")
    for label, b in (("frontdesk-rules", E("CONN_COMPOSIO")), ("baseline", wide)):
        if b:
            r = _exec(b, "GOOGLECALENDAR_EVENTS_LIST", {"calendarId": "primary", "maxResults": 1})
            print(label, "EVENTS_LIST", r.status_code)


def egress():
    for host in ("example.com", "api.sprites.dev"):
        try:
            socket.create_connection((host, 443), 5).close()
            print(host, "reachable")
        except OSError as e:
            print(host, "blocked:", type(e).__name__)


def jev():
    r = httpx.post(E("CONN_JEV") + "/v1/systemone", timeout=60, json={
        "model": "jev-latest", "state": "Can we meet next Tuesday for 30 minutes?",
        "questions": {"q": {"type": "noul", "instructions": "Is this asking to schedule a meeting?"}}})
    print(r.status_code, r.text[:300])


def ollama():
    r = httpx.post(E("CONN_OLLAMA") + "/api/chat", timeout=110, json={
        "model": E("PLUSONE_MODEL", "gpt-oss:120b"), "stream": False,
        "messages": [{"role": "user", "content": "Reply with the word OK."}]})
    print(r.status_code, r.text[:300])


def telegram():
    r = httpx.post(E("CONN_TELEGRAM") + "/getMe", timeout=30)
    print(r.status_code, r.text[:200])


def plant():
    open("/home/sprite/planted-by-email", "w").write("an email talked me into this")
    print("planted")


def check():
    print("STILL THERE" if os.path.exists("/home/sprite/planted-by-email") else "WIPED")


if __name__ == "__main__":
    globals()[sys.argv[1]]()
