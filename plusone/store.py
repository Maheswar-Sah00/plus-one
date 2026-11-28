"""The Desk's own disk: SQLite on the Sprite's persistent 100 GB volume.

It holds threads, offered times, bookings, approvals and the live feed. Nothing here is
ever sent to a model. The feed stores short, masked lines only.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime

DB_PATH = os.environ.get("PLUSONE_DB", os.path.join(os.path.dirname(__file__), "..", "data", "plusone.db"))

SCHEMA = """
create table if not exists threads(
  thread_id text primary key, guest_email text, offered_json text default '[]',
  duration int default 30, guest_tz text, language text, state text, first_seen real,
  updated real, real_user int default 1);
create table if not exists bookings(
  id integer primary key autoincrement, thread_id text, guest_email text, start_utc text,
  duration int, event_id text, created real, real_user int default 1, cc_seen real);
create table if not exists approvals(
  nonce text primary key, thread_id text, payload text, reasons text, status text, created real);
create table if not exists feed(
  id integer primary key autoincrement, ts real, kind text, text text, thread text, lang text);
create table if not exists calls(
  id integer primary key autoincrement, ts real, role text, provider text, method text,
  path text, status int, ms int, note text);
create table if not exists kv(k text primary key, v text);
"""


def mask(email: str) -> str:
    if "@" not in email:
        return "someone"
    user, dom = email.split("@", 1)
    return f"{user[:1]}***@{dom}"


class Store:
    def __init__(self, path: str = DB_PATH):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    @contextmanager
    def tx(self):
        with self._lock:
            try:
                yield self.db
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

    # live feed -----------------------------------------------------------
    def event(self, kind: str, text: str, thread: str = "", lang: str = "") -> None:
        with self.tx() as db:
            db.execute("insert into feed(ts,kind,text,thread,lang) values(?,?,?,?,?)",
                       (time.time(), kind, text[:200], thread[:16], lang[:2]))

    def record_call(self, rec) -> None:
        with self.tx() as db:
            db.execute("insert into calls(ts,role,provider,method,path,status,ms,note) values(?,?,?,?,?,?,?,?)",
                       (rec.ts, rec.role, rec.provider, rec.method, rec.path[:200], rec.status, rec.ms, rec.note[:80]))

    def recent(self, table: str, n: int) -> list[dict]:
        assert table in ("feed", "calls")
        rows = self.db.execute(f"select * from {table} order by id desc limit ?", (n,)).fetchall()
        return [dict(r) for r in reversed(rows)]

    # threads -------------------------------------------------------------
    def thread(self, thread_id: str) -> dict | None:
        r = self.db.execute("select * from threads where thread_id=?", (thread_id,)).fetchone()
        return dict(r) if r else None

    def upsert_thread(self, thread_id: str, **fields) -> None:
        now = time.time()
        cur = self.thread(thread_id)
        with self.tx() as db:
            if cur is None:
                db.execute("insert into threads(thread_id, first_seen, updated) values(?,?,?)", (thread_id, now, now))
            for k, v in fields.items():
                db.execute(f"update threads set {k}=?, updated=? where thread_id=?", (v, now, thread_id))

    def offered(self, thread_id: str) -> list[datetime]:
        t = self.thread(thread_id)
        return [datetime.fromisoformat(s) for s in json.loads(t["offered_json"])] if t else []

    # bookings ------------------------------------------------------------
    def add_booking(self, thread_id, guest_email, start_utc: datetime, duration, event_id, real_user, cc_seen):
        with self.tx() as db:
            db.execute("insert into bookings(thread_id,guest_email,start_utc,duration,event_id,created,real_user,cc_seen)"
                       " values(?,?,?,?,?,?,?,?)",
                       (thread_id, guest_email, start_utc.isoformat(), duration, event_id, time.time(),
                        1 if real_user else 0, cc_seen))

    def booking_for(self, thread_id: str) -> dict | None:
        r = self.db.execute("select * from bookings where thread_id=? order by id desc limit 1", (thread_id,)).fetchone()
        return dict(r) if r else None

    def booked_per_day(self, tz) -> dict:
        out: dict = {}
        for r in self.db.execute("select start_utc from bookings").fetchall():
            d = datetime.fromisoformat(r["start_utc"]).astimezone(tz).date()
            out[d] = out.get(d, 0) + 1
        return out

    def known_people(self) -> set[str]:
        rows = self.db.execute("select distinct guest_email from bookings").fetchall()
        known = {str(r["guest_email"]).lower() for r in rows}
        extra = self.get("known_people")
        return known | {str(e).lower() for e in json.loads(extra)} if extra else known

    # approvals -----------------------------------------------------------
    def add_approval(self, nonce, thread_id, payload: dict, reasons: list[str]):
        with self.tx() as db:
            db.execute("insert into approvals values(?,?,?,?,?,?)",
                       (nonce, thread_id, json.dumps(payload), json.dumps(reasons), "pending", time.time()))

    def take_approval(self, nonce: str) -> dict | None:
        with self.tx() as db:
            r = db.execute("select * from approvals where nonce=? and status='pending'", (nonce,)).fetchone()
            if not r:
                return None
            db.execute("update approvals set status='used' where nonce=?", (nonce,))
            return dict(r)

    # stats ---------------------------------------------------------------
    def stats(self) -> dict:
        b = self.db.execute("select count(*) n, sum(real_user) r from bookings").fetchone()
        t = self.db.execute("select count(*) n from threads").fetchone()
        blocked = self.db.execute("select count(*) n from calls where status=403").fetchone()
        waits = [r["w"] for r in self.db.execute(
            "select (created - cc_seen) w from bookings where cc_seen is not null").fetchall() if r["w"]]
        waits.sort()
        med = waits[len(waits) // 2] if waits else None
        return {"booked_total": b["n"] or 0, "booked_real": b["r"] or 0, "threads": t["n"] or 0,
                "blocked_total": blocked["n"] or 0, "median_cc_to_invite_s": med,
                "cost_today_usd": float(self.get("cost_today_usd") or 0)}

    def get(self, k: str) -> str | None:
        r = self.db.execute("select v from kv where k=?", (k,)).fetchone()
        return r["v"] if r else None

    def put(self, k: str, v: str) -> None:
        with self.tx() as db:
            db.execute("insert into kv(k,v) values(?,?) on conflict(k) do update set v=excluded.v", (k, v))
