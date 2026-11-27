"""Runs INSIDE a Sprite (shipped with the code). Called by scripts/killtests.py.

    python3 scripts/probe.py path|egress|jev|ollama|telegram|plant|check
"""
from __future__ import annotations

import os
import socket
import sys
from datetime import datetime, timedelta, timezone

import httpx

E = os.environ.get


def path():
    b, a = E("CONN_COMPOSIO"), E("COMPOSIO_CALENDAR_ACCOUNT")
    n = datetime.now(timezone.utc)

    def f(slug, args):
        return httpx.post(f"{b}/api/v3.1/tools/execute/{slug}",
                          json={"connected_account_id": a, "arguments": args}, timeout=60)
    r1 = f("GOOGLECALENDAR_FREE_BUSY_QUERY", {"items": ["primary"], "timeMin": n.isoformat(),
                                               "timeMax": (n + timedelta(days=2)).isoformat()})
    r2 = f("GOOGLECALENDAR_EVENTS_LIST", {"calendarId": "primary"})
    print("FREE_BUSY", r1.status_code, r1.text[:200].replace("\n", " "))
    print("EVENTS_LIST", r2.status_code, r2.text[:200].replace("\n", " "))
    print("PASS" if r1.status_code == 200 and r2.status_code == 403 else "FAIL")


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
