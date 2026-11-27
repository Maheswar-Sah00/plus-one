"""Hour-0 tests on real Sprites. Each answers a yes/no question that can kill the plan.

    python scripts/killtests.py               # all
    python scripts/killtests.py path restore  # some

Uses the same token as setup.py. Paid calls are tiny (one Jev call, one short model call).
"""
from __future__ import annotations

import os
import sys
import time

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.setup import DESK, EVAL, FRONT, GATEWAY, WORKDIR, cfg, client, exec_  # noqa: E402


def probe(c, sprite: str, name: str, arg: str = "") -> str:
    out = exec_(c, sprite, f"cd {WORKDIR} && set -a && . ./.env && set +a && "
                           f"python3 scripts/probe.py {name} {arg}".rstrip())
    print(out.strip()[-800:])
    return out


def k_wake(c):
    url = c.get(f"/v1/sprites/{DESK}").json().get("url", "")
    for i in range(3):
        t = time.monotonic()
        s = httpx.get(url.rstrip("/") + "/health", timeout=60).status_code
        print(f"Desk /health try {i}: {s} in {time.monotonic() - t:.2f}s")
        time.sleep(3)


def k_path(c):
    probe(c, FRONT, "path")  # PASS = free/busy 200, events list 403 from Fly


def k_scope(c):
    # Eval Sprite: front-desk rules 403, baseline 200 (demo calendar). Real Front desk: baseline 403.
    probe(c, EVAL, "baseline")
    b = cfg()["connectors"].get("composio_baseline")
    if b:
        probe(c, FRONT, "baseline", f"{GATEWAY}/{b['provider']}/{b['id']}")


def k_egress(c):
    probe(c, FRONT, "egress")  # want: example.com blocked, api.sprites.dev reachable


def k_restore(c):
    cp = cfg().get("frontdesk_checkpoint") or sys.exit("run `setup.py checkpoint` first")
    probe(c, FRONT, "plant")
    t = time.monotonic()
    r = c.post(f"/v1/sprites/{FRONT}/checkpoints/{cp}/restore")
    print("restore call:", r.status_code, f"{time.monotonic() - t:.1f}s")
    for _ in range(40):
        try:
            out = probe(c, FRONT, "check")
            if "WIPED" in out or "STILL" in out:
                print(f"Front desk back after {time.monotonic() - t:.1f}s")
                return
        except Exception:  # the Sprite is still coming back
            pass
        time.sleep(2)


def k_jev(c):
    probe(c, FRONT, "jev")


def k_ollama(c):
    probe(c, FRONT, "ollama")


def k_telegram(c):
    probe(c, DESK, "telegram")


if __name__ == "__main__":
    tests = sys.argv[1:] or ["wake", "path", "scope", "egress", "restore", "jev", "ollama", "telegram"]
    with client() as c:
        for t in tests:
            print(f"\n===== {t} =====")
            try:
                globals()[f"k_{t}"](c)
            except Exception as e:
                print("ERROR", type(e).__name__, str(e)[:300])
