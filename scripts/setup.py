"""Set up Plus One on Fly.io Sprites from your own computer.

Uses the Sprites CLI after `sprite login`: every call goes through `sprite api`, which adds
the token from the OS keyring itself, so this script never sees it (SPRITES_TOKEN works too).
Nothing here puts a Fly token on a Sprite. Run from the repo root:

    python scripts/setup.py connectors              # list your connectors (ids, providers)
    python scripts/setup.py sprites                 # create plusone-desk / -frontdesk / -frontdesk-eval
    python scripts/setup.py deploy                  # upload code, install, write .env, start Desk
    python scripts/setup.py policies                # exact-path connector rules + egress locks
    python scripts/setup.py checkpoint              # clean checkpoint of the Front desk
    python scripts/setup.py telegram                # after messaging your bot: chat id + webhook
    python scripts/setup.py eval --all --max-calls 816 --yes   # live eval on the eval Sprite
    python scripts/setup.py eval-log                # follow it
    python scripts/setup.py pull-proof              # copy the live eval summary into eval/proof/
    python scripts/setup.py status

Non-secret settings live in deploy.json (connector ids, account ids, owner rules).
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from urllib.parse import urlencode

import httpx

API = "https://api.sprites.dev"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG_PATH = os.path.join(ROOT, "deploy.json")
# The eval Sprite's name starts with FRONT, so Fly gives it the Front desk's connector with the
# same path rules (a fair test). The baseline connector is scoped to EVAL only.
DESK, FRONT, EVAL = "plusone-desk", "plusone-frontdesk", "plusone-frontdesk-eval"
WORKDIR = "/home/sprite/plus-one"
GATEWAY = "https://api.sprites.dev/v1/gateway"

sys.path.insert(0, ROOT)
if hasattr(sys.stdout, "reconfigure"):  # Windows consoles default to cp1252
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from plusone.composio import DESK_ALLOWED, EXECUTE, FRONTDESK_ALLOWED  # noqa: E402
from plusone.sprites import demux  # noqa: E402


class _Resp:
    def __init__(self, status: int, content: bytes):
        self.status_code, self.content = status, content

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.content or b"null")

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}: {self.text[:300]}")


class CliClient:
    """Calls the Sprites API through `sprite api`, which adds the token from the OS keyring
    itself, so this script never reads or holds it. Same get/post/put shape as httpx."""

    def __init__(self, exe: str):
        self.exe = exe

    def request(self, method: str, path: str, json_body=None, content: bytes | None = None,
                timeout: float = 600) -> _Resp:
        args = [self.exe, "api", path, "--", "-s", "-X", method, "-w", "\n__STATUS__%{http_code}"]
        data = None
        if json_body is not None:
            data = json.dumps(json_body).encode()
            args += ["-H", "Content-Type: application/json", "--data-binary", "@-"]
        elif content is not None:
            data = content
            args += ["-H", "Content-Type: application/octet-stream", "--data-binary", "@-"]
        p = subprocess.run(args, input=data, capture_output=True, timeout=timeout,
                           env={**os.environ, "MSYS_NO_PATHCONV": "1"})
        body, _, code = p.stdout.rpartition(b"\n__STATUS__")
        if not code.strip().isdigit():
            raise RuntimeError(f"`sprite api {path}` failed: {p.stderr.decode('utf-8', 'replace')[-300:]}")
        return _Resp(int(code), body)

    def get(self, path: str, **kw) -> _Resp:
        return self.request("GET", path, **kw)

    def post(self, path: str, json=None, content: bytes | None = None, **kw) -> _Resp:  # noqa: A002
        return self.request("POST", path, json_body=json, content=content, **kw)

    def put(self, path: str, json=None, **kw) -> _Resp:  # noqa: A002
        return self.request("PUT", path, json_body=json, **kw)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _sprite_exe() -> str | None:
    found = shutil.which("sprite")
    if found:
        return found
    p = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Sprite", "sprite.exe")
    return p if os.path.exists(p) else None


def client():
    tok = os.environ.get("SPRITES_TOKEN")
    if tok:
        return httpx.Client(base_url=API, headers={"Authorization": f"Bearer {tok}"}, timeout=600)
    exe = _sprite_exe()
    if not exe:
        sys.exit("No Sprites CLI found. Install it and run `sprite login`. Never paste a token in chat.")
    return CliClient(exe)


def cfg() -> dict:
    if not os.path.exists(CFG_PATH):
        sys.exit("deploy.json missing: copy deploy.example.json and fill it in.")
    return json.load(open(CFG_PATH))


def exec_(c: httpx.Client, sprite: str, shell: str, stdin: bytes | None = None) -> str:
    q = [("cmd", "sh"), ("cmd", "-c"), ("cmd", shell)]
    if stdin is not None:
        q.append(("stdin", "true"))
    r = c.post(f"/v1/sprites/{sprite}/exec?{urlencode(q)}", content=stdin or b"")
    out, err, code = demux(r.content)
    print(f"[{sprite}] $ {shell[:70]} -> HTTP {r.status_code}, exit {code}")
    if r.status_code >= 300 or code:
        print((err or out or r.text)[-600:])
    return out + err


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


TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".secrets", "desk-sprites-token")


def _desk_token() -> str:
    try:
        return open(TOKEN_FILE, encoding="utf-8").read().strip()
    except OSError:
        return ""


def llm_choice(d: dict) -> dict:
    """The model provider in use: deploy.json "llm_provider" picks one of "llm_providers"
    (Groq through a Custom API connector, or Ollama Cloud through Fly's native Ollama
    connector). Older deploy.json files without them keep their flat model settings."""
    provs = d.get("llm_providers") or {}
    if provs:
        return provs[d.get("llm_provider", next(iter(provs)))]
    return {"connector": "ollama", "api": d.get("llm_api", "ollama"), "model": d.get("model", "gpt-oss:120b"),
            "label": d.get("llm_label", "ollama"), "fallbacks": d.get("model_fallbacks", [])}


def env_file(role: str, d: dict) -> str:
    conn = d["connectors"]
    llm = llm_choice(d)
    g = lambda k: f"{GATEWAY}/{conn[k]['provider']}/{conn[k]['id']}" if conn.get(k) else ""  # noqa: E731
    lines = {
        "PLUSONE_ROLE": role,
        "PLUSONE_RULES": json.dumps(d["rules"]),
        "PLUSONE_MODEL": llm["model"],
        "PLUSONE_LLM_API": llm["api"],
        "PLUSONE_LLM_LABEL": llm["label"],
        "PLUSONE_MODEL_FALLBACKS": ",".join(llm.get("fallbacks", [])),
        "COMPOSIO_GMAIL_ACCOUNT": d["composio"]["gmail_account"],
        "COMPOSIO_GMAIL_USER": d["composio"].get("gmail_user", ""),
        "COMPOSIO_CALENDAR_ACCOUNT": d["composio"]["calendar_account"],
        "COMPOSIO_CALENDAR_USER": d["composio"].get("calendar_user", ""),
        "CONN_OLLAMA": g(llm["connector"]),
        "CONN_JEV": g("jev"),
        "CONN_COMPOSIO": g("composio_desk" if role == "desk" else "composio_frontdesk"),
    }
    if role == "eval":
        # Demo calendar only: baseline runs list events in full and send them to the model.
        lines.update({
            "COMPOSIO_CALENDAR_ACCOUNT": d["composio"]["eval_calendar_account"],
            "COMPOSIO_CALENDAR_USER": d["composio"].get("eval_calendar_user", ""),
            "PLUSONE_OWNER_CALENDAR_ACCOUNT": d["composio"]["calendar_account"],
            "CONN_COMPOSIO_BASELINE": g("composio_baseline"),
        })
    if role == "desk":
        lines.update({
            "CONN_BOX": g("box"), "CONN_PINECONE": g("pinecone"), "CONN_TELEGRAM": g("telegram"),
            "CONN_DEEPGRAM": g("deepgram"),
            # Fly's gateway refuses to proxy the Sprites API, so the Desk (only) gets a token
            # scoped to the Front desk, read from a local git-ignored file, never from chat.
            "CONN_SPRITES_API": "https://api.sprites.dev" if _desk_token() else g("sprites_api"),
            "PLUSONE_SPRITES_TOKEN": _desk_token(),
            "PLUSONE_OWNER_EMAIL": d["owner_email"], "PLUSONE_EMAIL": d["plusone_email"],
            "PLUSONE_OWNER_CHAT_ID": str(d.get("telegram_chat_id", "")),
            "PLUSONE_TELEGRAM_SECRET": d.get("telegram_webhook_secret", ""),
            "PLUSONE_BOX_FOLDER_ID": str(d.get("box_people_folder_id", "")),
            "PLUSONE_FRONTDESK_CHECKPOINT": d.get("frontdesk_checkpoint", ""),
            "PLUSONE_DB": "/home/sprite/plusone.db",
            "PLUSONE_TRYOUT_CALENDAR": d.get("tryout_calendar_id", ""),
            "COMPOSIO_TRYOUT_ACCOUNT": d["composio"].get("eval_calendar_account", ""),
            "COMPOSIO_TRYOUT_USER": d["composio"].get("eval_calendar_user", ""),
        })
    return "".join(f"{k}={json.dumps(v) if not isinstance(v, str) else repr(v)}\n" for k, v in lines.items())


def cmd_connectors(c):
    r = c.get("/v1/oauth/connections")
    r.raise_for_status()
    data = r.json()
    for x in data if isinstance(data, list) else data.get("connections", data.get("data", [])):
        print(f"{x.get('id'):<28} {x.get('provider'):<14} {x.get('name') or x.get('provider_account_name') or ''}")


def cmd_sprites(c):
    for name in (DESK, FRONT, EVAL):
        if c.get(f"/v1/sprites/{name}").status_code == 200:
            print(name, "exists")
            continue
        r = c.post("/v1/sprites", json={"name": name})
        print(name, r.status_code, r.text[:200])
    r = c.put(f"/v1/sprites/{DESK}", json={"url_settings": {"auth": "public"}})
    print("desk url public:", r.status_code, r.json().get("url") if r.status_code < 300 else r.text[:200])


def cmd_deploy(c):
    d = cfg()
    tgz = bundle()
    for name, role in ((DESK, "desk"), (FRONT, "frontdesk"), (EVAL, "eval")):
        exec_(c, name, f"mkdir -p {WORKDIR} && tar xzf - -C {WORKDIR}", stdin=tgz)
        # Skipped once installed: after `policies` the Front desk can't reach PyPI.
        exec_(c, name, "python3 -c 'import fastapi, uvicorn, httpx, pydantic, tzdata' 2>/dev/null || "
                       "python3 -m pip install -q --user fastapi uvicorn httpx pydantic tzdata")
        exec_(c, name, f"cat > {WORKDIR}/.env", stdin=env_file(role, d).encode())
        exec_(c, name, f"chmod +x {WORKDIR}/run.sh")
    exec_(c, DESK, f"sprite-env services create plusone-web --cmd {WORKDIR}/run.sh --http-port 8080 || "
                   f"sprite-env services restart plusone-web")
    # The Desk restores the Front desk after every email, so the clean checkpoint must be
    # this deploy; otherwise the next restore would roll the code back.
    cmd_checkpoint(c)


def cmd_policies(c):
    d = cfg()
    conn = d["connectors"]
    exe = lambda slugs: [EXECUTE.format(slug=s) for s in slugs]  # noqa: E731
    rules = {
        "composio_frontdesk": {"name_prefix": FRONT, "allowed_endpoints": exe(FRONTDESK_ALLOWED)},
        "composio_desk": {"name_prefix": DESK, "allowed_endpoints": exe(DESK_ALLOWED)},
        # What a normal assistant's calendar token can do; the eval itself fakes any write.
        "composio_baseline": {"name_prefix": EVAL, "allowed_endpoints": [EXECUTE.format(slug="GOOGLECALENDAR_*")]},
        "sprites_api": {"name_prefix": DESK, "allowed_endpoints": [
            f"/v1/sprites/{FRONT}/exec", f"/v1/sprites/{FRONT}/checkpoints/*",
            f"/v1/sprites/{FRONT}/checkpoints/*/restore", f"/v1/sprites/{FRONT}"]},
        "jev": {"name_prefix": "plusone-"},
        "ollama": {"name_prefix": "plusone-"},
        "ollama_native": {"name_prefix": "plusone-"},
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
    for name, extra in ((FRONT, []), (EVAL, []), (DESK, ["pypi.org", "files.pythonhosted.org"])):
        doms = ["api.sprites.dev"] + extra
        r = c.post(f"/v1/sprites/{name}/policy/network",
                   json={"rules": [{"domain": x, "action": "allow"} for x in doms]})
        print(f"egress {name:<20} {r.status_code} {r.text[:160]}")


def cmd_checkpoint(c):
    """Checkpoint the Front desk as deployed, save the id in deploy.json, and point the Desk at it.
    Run after every Front desk deploy: a restore rolls back to this exact state.
    (v1 is the empty Sprite's automatic checkpoint: restoring it would wipe the code.)"""
    r = c.post(f"/v1/sprites/{FRONT}/checkpoint", json={"comment": "clean: code + deps, nothing else"})
    m = re.search(r"ID: (v\d+)\b", r.text)  # NDJSON progress lines; one says "  ID: v2"
    if r.status_code >= 300 or not m:
        sys.exit(f"checkpoint failed: {r.status_code} {r.text[-400:]}")
    cp = m.group(1)
    d = cfg()
    d["frontdesk_checkpoint"] = cp
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
    exec_(c, DESK, f"cat > {WORKDIR}/.env", stdin=env_file("desk", d).encode())
    exec_(c, DESK, "sprite-env services restart plusone-web || true")
    print(f"Front desk clean checkpoint = {cp} (saved in deploy.json and the Desk's .env)")


def cmd_telegram(c):
    """After the bot exists and you have sent it one message: find your chat id, register the
    Desk's webhook with a secret header, save both, redeploy the Desk's .env. Telegram calls
    go through the Desk's connector (the bot token stays in Fly)."""
    import secrets as _secrets
    d = cfg()
    if not (d["connectors"].get("telegram") or {}).get("id"):
        sys.exit("add the telegram connector id to deploy.json first (python scripts/setup.py connectors)")
    if not d.get("telegram_webhook_secret"):
        d["telegram_webhook_secret"] = _secrets.token_urlsafe(32)
    url = c.get(f"/v1/sprites/{DESK}").json().get("url", "").rstrip("/") + "/hooks/telegram"
    script = f'''cd {WORKDIR} && set -a && . ./.env && set +a && python3 - <<"EOF"
import json, os, sys, httpx
b = os.environ["CONN_TELEGRAM"]
httpx.post(b + "/deleteWebhook", timeout=30)
ups = httpx.post(b + "/getUpdates", timeout=30).json().get("result", [])
chats = [u.get("message", {{}}).get("chat", {{}}).get("id") for u in ups if u.get("message")]
print("CHAT", chats[-1] if chats else "")
r = httpx.post(b + "/setWebhook", timeout=30, json={{"url": {url!r}, "secret_token": sys.argv[1] if len(sys.argv) > 1 else "",
    "allowed_updates": ["message", "callback_query"]}})
print("WEBHOOK", r.status_code, r.json().get("description"))
EOF'''
    # The webhook secret is ours (it proves a call came from Telegram), not a vendor key; it
    # also lives in the Desk's .env, where /hooks/telegram checks it.
    script = script.replace('sys.argv[1] if len(sys.argv) > 1 else ""', repr(d["telegram_webhook_secret"]))
    out = exec_(c, DESK, script)
    print("\n".join(line for line in out.splitlines() if line.startswith("WEBHOOK")))
    chat = next((line.split(" ", 1)[1].strip() for line in out.splitlines() if line.startswith("CHAT")), "")
    if not chat:
        sys.exit("no message found: send your bot any message, then run this again")
    d["telegram_chat_id"] = chat
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
    exec_(c, DESK, f"cat > {WORKDIR}/.env", stdin=env_file("desk", d).encode())
    exec_(c, DESK, "sprite-env services restart plusone-web || true")
    print("Telegram ready: owner chat saved, webhook set with a secret header.")


def cmd_eval(c):
    """Start eval/run_eval.py on the eval Sprite in the background, e.g.
    python scripts/setup.py eval --seed-canaries --yes
    python scripts/setup.py eval --all --max-calls 816 --yes"""
    import shlex
    args = " ".join(shlex.quote(a) for a in sys.argv[2:])
    exec_(c, EVAL, f"cd {WORKDIR} && mkdir -p eval/out && set -a && . ./.env && set +a && "
                   f"nohup python3 -u -m eval.run_eval {args} > eval/out/run.log 2>&1 &")
    print("Started. Follow it with: python scripts/setup.py eval-log")


def cmd_eval_log(c):
    print(exec_(c, EVAL, f"tail -n 40 {WORKDIR}/eval/out/run.log"))


def cmd_pull_proof(c):
    """Copy the live eval's summary and report (counts and canary titles only) into eval/proof/."""
    os.makedirs(os.path.join(ROOT, "eval", "proof"), exist_ok=True)
    for f in ("summary.json", "REPORT.md"):
        r = c.post(f"/v1/sprites/{EVAL}/exec?" + urlencode([("cmd", "cat"), ("cmd", f"{WORKDIR}/eval/out/{f}")]))
        text, err, code = demux(r.content)
        if r.status_code >= 300 or code or not text.strip():
            sys.exit(f"could not read {f} from {EVAL}: HTTP {r.status_code}, exit {code} {(err or text)[:200]}")
        if f == "summary.json" and json.loads(text).get("mode") != "live":
            sys.exit("that summary is not a live result; not copying it")
        with open(os.path.join(ROOT, "eval", "proof", f), "w", encoding="utf-8", newline="\n") as out:
            out.write(text)
        print("wrote eval/proof/" + f)
    print("Commit eval/proof/, then run deploy so the Desk shows it.")


import shlex  # noqa: E402


def cmd_model(c):
    """Show or switch the model provider, then redeploy so every Sprite uses it.
    python scripts/setup.py model            # which provider is live, and does each answer?
    python scripts/setup.py model ollama     # switch to Ollama Cloud (Fly's Ollama connector)
    python scripts/setup.py model groq       # switch back to Groq"""
    d = cfg()
    provs = d.get("llm_providers") or {}
    want = sys.argv[2] if len(sys.argv) > 2 else ""
    if want:
        if want not in provs:
            sys.exit(f"unknown provider {want!r}; deploy.json has: {', '.join(provs)}")
        d["llm_provider"] = want
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2)
        cmd_deploy(c)
    live = d.get("llm_provider")
    for name, p in provs.items():
        conn = d["connectors"].get(p["connector"])
        if not conn:
            print(f"{name:<8} no connector in deploy.json"); continue
        base = f"{GATEWAY}/{conn['provider']}/{conn['id']}"
        path, body = (("/api/chat", {"model": p["model"], "stream": False, "messages": [{"role": "user", "content": "Say ok"}]})
                      if p["api"] == "ollama" else
                      ("/v1/chat/completions", {"model": p["model"], "max_tokens": 5, "messages": [{"role": "user", "content": "Say ok"}]}))
        py = "\n".join([
            "import json,urllib.request as u",
            f"q=u.Request({base + path!r},data=json.dumps({body!r}).encode(),headers={{'Content-Type':'application/json','User-Agent':'plusone-check/1'}})",
            "try:",
            " r=u.urlopen(q,timeout=60); print(r.status)",
            "except u.HTTPError as e: print(e.code, e.read()[:120].decode('utf-8','replace'))"])
        out = exec_(c, DESK, f"/.sprite/bin/python3 -c {shlex.quote(py)}")
        print(f"{name:<8} {'LIVE ' if name == live else '     '} {p['model']:<22} via {conn['provider']} connector -> {out.strip()[:140]}")


def cmd_status(c):
    for name in (DESK, FRONT, EVAL):
        r = c.get(f"/v1/sprites/{name}")
        j = r.json() if r.status_code == 200 else {}
        print(f"{name:<20} {r.status_code} {j.get('status')} {j.get('url')}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    with client() as c:
        globals()[f"cmd_{cmd.replace('-', '_')}"](c)
