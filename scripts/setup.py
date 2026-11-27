"""Set up Plus One on Fly.io Sprites from your own computer.

Needs SPRITES_TOKEN in the environment (create it at https://sprites.dev/account).
The token stays on your computer. Run from the repo root:

    python scripts/setup.py connectors              # list your connectors (ids, providers)
    python scripts/setup.py sprites                 # create plusone-desk / -frontdesk / -spare
    python scripts/setup.py deploy                  # upload code, install, write .env, start Desk
    python scripts/setup.py policies                # exact-path connector rules + egress locks
    python scripts/setup.py checkpoint              # clean checkpoint of the Front desk
    python scripts/setup.py status

Non-secret settings live in deploy.json (connector ids, account ids, owner rules).
"""
from __future__ import annotations

import io
import json
import os
import sys
import tarfile
from urllib.parse import urlencode

import httpx

API = "https://api.sprites.dev"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG_PATH = os.path.join(ROOT, "deploy.json")
DESK, FRONT, SPARE = "plusone-desk", "plusone-frontdesk", "plusone-spare"
WORKDIR = "/home/sprite/plus-one"
GATEWAY = "https://api.sprites.dev/v1/gateway"

sys.path.insert(0, ROOT)
from plusone.composio import DESK_ALLOWED, EXECUTE, FRONTDESK_ALLOWED  # noqa: E402


def _token_from_cli() -> str | None:
    """After `sprite login` + `sprite org keyring disable`, the CLI keeps its token here."""
    p = os.path.join(os.path.expanduser("~"), ".sprites", "sprites.json")
    if not os.path.exists(p):
        return None

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if "token" in k.lower() and isinstance(v, str) and len(v) > 20:
                    return v
                hit = walk(v)
                if hit:
                    return hit
        elif isinstance(o, list):
            for v in o:
                hit = walk(v)
                if hit:
                    return hit
        return None
    return walk(json.load(open(p)))


def client() -> httpx.Client:
    tok = os.environ.get("SPRITES_TOKEN") or _token_from_cli()
    if not tok:
        sys.exit("No Sprites token. Run `sprite login` then `sprite org keyring disable` "
                 "(or set SPRITES_TOKEN). Never paste it in chat.")
    return httpx.Client(base_url=API, headers={"Authorization": f"Bearer {tok}"}, timeout=120)


def cfg() -> dict:
    if not os.path.exists(CFG_PATH):
        sys.exit("deploy.json missing: copy deploy.example.json and fill it in.")
    return json.load(open(CFG_PATH))


def exec_(c: httpx.Client, sprite: str, shell: str, stdin: bytes | None = None) -> str:
    q = [("cmd", "sh"), ("cmd", "-c"), ("cmd", shell)]
    if stdin is not None:
        q.append(("stdin", "true"))
    r = c.post(f"/v1/sprites/{sprite}/exec?{urlencode(q)}", content=stdin or b"")
    print(f"[{sprite}] $ {shell[:70]} -> {r.status_code}")
    if r.status_code >= 300:
        print(r.text[-600:])
    return r.text


def bundle() -> bytes:
    buf = io.BytesIO()
    skip = {".git", "data", "__pycache__", ".pytest_cache", "cache", "_shots", "out"}
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for base, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in skip]
            for f in files:
                if f in ("deploy.json",) or f.endswith((".pyc", ".db", ".sqlite")):
                    continue
                full = os.path.join(base, f)
                tar.add(full, arcname=os.path.relpath(full, ROOT).replace(os.sep, "/"))
    return buf.getvalue()


def env_file(role: str, d: dict) -> str:
    conn = d["connectors"]
    g = lambda k: f"{GATEWAY}/{conn[k]['provider']}/{conn[k]['id']}" if conn.get(k) else ""  # noqa: E731
    lines = {
        "PLUSONE_ROLE": role,
        "PLUSONE_RULES": json.dumps(d["rules"]),
        "PLUSONE_MODEL": d.get("model", "gpt-oss:120b"),
        "COMPOSIO_GMAIL_ACCOUNT": d["composio"]["gmail_account"],
        "COMPOSIO_CALENDAR_ACCOUNT": d["composio"]["calendar_account"],
        "CONN_OLLAMA": g("ollama"),
        "CONN_JEV": g("jev"),
        "CONN_COMPOSIO": g("composio_frontdesk" if role == "frontdesk" else "composio_desk"),
    }
    if role == "desk":
        lines.update({
            "CONN_BOX": g("box"), "CONN_PINECONE": g("pinecone"), "CONN_TELEGRAM": g("telegram"),
            "CONN_DEEPGRAM": g("deepgram"), "CONN_SPRITES_API": g("sprites_api"),
            "PLUSONE_OWNER_EMAIL": d["owner_email"], "PLUSONE_EMAIL": d["plusone_email"],
            "PLUSONE_OWNER_CHAT_ID": str(d.get("telegram_chat_id", "")),
            "PLUSONE_TELEGRAM_SECRET": d.get("telegram_webhook_secret", ""),
            "PLUSONE_BOX_FOLDER_ID": str(d.get("box_people_folder_id", "")),
            "PLUSONE_FRONTDESK_CHECKPOINT": d.get("frontdesk_checkpoint", "v1"),
            "PLUSONE_DB": "/home/sprite/plusone.db",
            "PLUSONE_TRYOUT_CALENDAR": d.get("tryout_calendar_id", ""),
        })
    return "".join(f"{k}={json.dumps(v) if not isinstance(v, str) else repr(v)}\n" for k, v in lines.items())


def cmd_connectors(c):
    r = c.get("/v1/oauth/connections")
    r.raise_for_status()
    data = r.json()
    for x in data if isinstance(data, list) else data.get("connections", data.get("data", [])):
        print(f"{x.get('id'):<28} {x.get('provider'):<14} {x.get('name') or x.get('provider_account_name') or ''}")


def cmd_sprites(c):
    for name in (DESK, FRONT, SPARE):
        r = c.put(f"/v1/sprites/{name}", json={"name": name})
        print(name, r.status_code, r.text[:200])
    r = c.put(f"/v1/sprites/{DESK}", json={"url_settings": {"auth": "public"}})
    print("desk url public:", r.status_code, r.json().get("url") if r.status_code < 300 else r.text[:200])


def cmd_deploy(c):
    d = cfg()
    tgz = bundle()
    for name, role in ((DESK, "desk"), (FRONT, "frontdesk"), (SPARE, "desk")):
        exec_(c, name, f"mkdir -p {WORKDIR} && tar xzf - -C {WORKDIR}", stdin=tgz)
        exec_(c, name, f"cd {WORKDIR} && python3 -m pip install -q --user fastapi uvicorn httpx pydantic tzdata")
        exec_(c, name, f"cat > {WORKDIR}/.env", stdin=env_file(role, d).encode())
        exec_(c, name, f"chmod +x {WORKDIR}/run.sh")
    exec_(c, DESK, f"sprite-env services create plusone-web --cmd {WORKDIR}/run.sh --http-port 8080 || "
                   f"sprite-env services restart plusone-web")


def cmd_policies(c):
    d = cfg()
    conn = d["connectors"]
    exe = lambda slugs: [EXECUTE.format(slug=s) for s in slugs]  # noqa: E731
    rules = {
        "composio_frontdesk": {"name_prefix": FRONT, "allowed_endpoints": exe(FRONTDESK_ALLOWED)},
        "composio_desk": {"name_prefix": DESK, "allowed_endpoints": exe(DESK_ALLOWED)},
        "sprites_api": {"name_prefix": DESK, "allowed_endpoints": [
            f"/v1/sprites/{FRONT}/exec", f"/v1/sprites/{FRONT}/checkpoints/*", f"/v1/sprites/{FRONT}"]},
        "jev": {"name_prefix": "plusone-"},
        "ollama": {"name_prefix": "plusone-"},
        "box": {"name_prefix": DESK},
        "pinecone": {"name_prefix": DESK},
        "telegram": {"name_prefix": DESK},
        "deepgram": {"name_prefix": DESK},
    }
    for key, pol in rules.items():
        if not conn.get(key):
            print(f"skip {key}: not in deploy.json")
            continue
        body = {"access_policy": {"allow_all": False, **pol}}
        r = c.put(f"/v1/oauth/connections/{conn[key]['id']}", json=body)
        print(f"{key:<18} {r.status_code} {r.text[:160]}")
    # Egress: both Sprites may reach only Fly's gateway (and PyPI for the Desk's installs).
    for name, extra in ((FRONT, []), (DESK, ["pypi.org", "files.pythonhosted.org"])):
        doms = ["api.sprites.dev"] + extra
        r = c.post(f"/v1/sprites/{name}/policy/network",
                   json={"rules": [{"domain": x, "action": "allow"} for x in doms]})
        print(f"egress {name:<20} {r.status_code} {r.text[:160]}")


def cmd_checkpoint(c):
    r = c.post(f"/v1/sprites/{FRONT}/checkpoint", json={"comment": "clean: code + deps, nothing else"})
    print(r.status_code, r.text[-400:])
    print("Put the checkpoint id (e.g. v1) into deploy.json as frontdesk_checkpoint, then run deploy for the Desk.")


def cmd_status(c):
    for name in (DESK, FRONT, SPARE):
        r = c.get(f"/v1/sprites/{name}")
        j = r.json() if r.status_code == 200 else {}
        print(f"{name:<20} {r.status_code} {j.get('status')} {j.get('url')}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    with client() as c:
        globals()[f"cmd_{cmd}"](c)
