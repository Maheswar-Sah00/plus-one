"""The Desk: the persistent Sprite that holds memory and the right to book.

It never reads a stranger's raw email with a model. From a new-mail webhook it takes
only the thread id and the addresses (parsed by code), hands the thread to the
throwaway Front desk, and acts on the typed result it gets back.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import llm
from .composio import DESK_ALLOWED, FRONTDESK_ALLOWED, Composio, ToolFailed, free_busy
from .config import (CALENDAR_ACCOUNT, CALENDAR_USER, GMAIL_ACCOUNT, GMAIL_USER, TRYOUT_ACCOUNT, TRYOUT_USER,
                     Connectors, OwnerRules)
from .gateway import CallRecord, Gateway
from .memory import Box, People, parse_prefs
from .notify import Deepgram, Telegram
from .rules import Decision, decide
from .schema import EMAIL, FrontdeskResult, Job
from .slots import format_slot, propose_slots
from .sprites import keep_awake, restore_frontdesk, run_frontdesk
from .store import Store, mask

UTC = timezone.utc
ADDR = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}")
OWNER_EMAIL = os.environ.get("PLUSONE_OWNER_EMAIL", "").lower()
PLUSONE_EMAIL = os.environ.get("PLUSONE_EMAIL", "").lower()
TRYOUT_CALENDAR = os.environ.get("PLUSONE_TRYOUT_CALENDAR", "")
PROOF_PATH = os.path.join(os.path.dirname(__file__), "..", "eval", "proof", "summary.json")


def _find_message(obj) -> dict | None:
    """Composio wraps trigger payloads differently by version; find the dict with a thread id."""
    if isinstance(obj, dict):
        if "thread_id" in obj or "threadId" in obj:
            return obj
        for v in obj.values():
            hit = _find_message(v)
            if hit:
                return hit
    return None


def _headers(msg: dict) -> dict[str, str]:
    hs = (msg.get("payload") or {}).get("headers") or []
    return {h.get("name", "").lower(): str(h.get("value", "")) for h in hs if isinstance(h, dict)}


class Desk:
    def __init__(self, store: Store, conn: Connectors, rules: OwnerRules,
                 gw: Gateway | None = None, frontdesk_local=None):
        self.store, self.conn, self.rules = store, conn, rules
        self.gw = gw or Gateway(role="desk", recorder=store.record_call)
        self.cal = Composio(self.gw, conn.composio, CALENDAR_ACCOUNT, CALENDAR_USER)
        self.mail = Composio(self.gw, conn.composio, GMAIL_ACCOUNT, GMAIL_USER)
        # Visitors' try-outs book on the demo calendar when one is set, never the owner's.
        self.demo_cal = (Composio(self.gw, conn.composio, TRYOUT_ACCOUNT, TRYOUT_USER)
                         if TRYOUT_ACCOUNT else None)
        self.box = Box(self.gw, conn.box)
        self.people = People(self.gw, conn.pinecone)
        self.tg = Telegram(self.gw, conn.telegram)
        self.dg = Deepgram(self.gw, conn.deepgram)
        self.frontdesk_local = frontdesk_local  # tests only: callable(job) -> (result, calls)
        self.owner = ZoneInfo(rules.tz)
        self.first = rules.name.split()[0]
        self._busy_lock = threading.Lock()

    # ------------------------------------------------------------------ mail
    def on_mail(self, envelope: dict) -> str:
        status = self._on_mail(envelope)
        # Last webhook outcome, for debugging the trigger (no addresses, no content).
        self.store.put("last_hook", json.dumps({"ts": time.time(), "status": status}))
        return status

    def _on_mail(self, envelope: dict) -> str:
        msg = _find_message(envelope)
        if not msg:
            return "ignored: no message"
        thread_id = str(msg.get("thread_id") or msg.get("threadId"))
        h = _headers(msg)
        sender = (ADDR.findall(str(msg.get("sender") or h.get("from", ""))) or [""])[0].lower()
        rcpts = [a.lower() for a in ADDR.findall(" ".join([str(msg.get("to", "")), h.get("to", ""), h.get("cc", "")]))]
        if h.get("auto-submitted", "no").lower() != "no" or "mailer-daemon" in sender:
            return "ignored: automatic message"
        if sender == PLUSONE_EMAIL:
            return "ignored: our own message"
        if sender == OWNER_EMAIL:  # the owner cc'd Plus One: the guest is the other person
            others = [a for a in rcpts if a not in (OWNER_EMAIL, PLUSONE_EMAIL)]
            if not others:
                return "ignored: no guest"
            guest = others[0]
        else:
            guest = sender
        if not EMAIL.match(guest):
            return "ignored: bad address"
        # Webhooks can be delivered twice; a second delivery must not send a second reply.
        mid = str(msg.get("message_id") or msg.get("id") or "")[:64]
        if mid:
            if self.store.get(f"seen_msg:{mid}"):
                return "ignored: duplicate"
            self.store.put(f"seen_msg:{mid}", "1")
        threading.Thread(target=self._handle_thread, args=(thread_id, guest), daemon=True).start()
        return "accepted"

    def _job(self, thread_id: str, guest: str, **kw) -> Job:
        note = self.box.read_note(guest) if self.conn.box else ""
        p = parse_prefs(note)
        t = self.store.thread(thread_id) or {}
        return Job(thread_id=thread_id, guest_email=guest, offered_slots=self.store.offered(thread_id),
                   duration_hint=(t.get("duration") if t.get("state") else None) or p.duration,
                   prefer_hint=p.prefer,
                   owner_first=self.first, rules_json=self.rules.to_json(), **kw)

    def _frontdesk(self, job: Job) -> FrontdeskResult:
        if self.frontdesk_local:
            res, calls = self.frontdesk_local(job)
        else:
            res, calls = run_frontdesk(self.gw, self.conn.sprites_api, job)
        for c in calls:
            self.store.record_call(CallRecord(**{**c, "role": "frontdesk"}))
        return res

    def _restore_later(self) -> None:
        if self.frontdesk_local or not self.conn.sprites_api:
            return

        def go():
            try:
                if restore_frontdesk(self.gw, self.conn.sprites_api):
                    self.store.put("frontdesk_restored", str(time.time()))
                    self.store.event("restored", "Front desk wiped back to its clean checkpoint")
            except Exception as e:  # never let cleanup take the Desk down
                self.store.event("refused", f"restore failed: {type(e).__name__}")
        threading.Thread(target=go, daemon=True).start()

    def _handle_thread(self, thread_id: str, guest: str) -> None:
        with keep_awake(), self._busy_lock:
            seen = self.store.thread(thread_id)
            self.store.upsert_thread(thread_id, guest_email=guest)
            if not seen:
                self.store.event("email_in", f"New thread with {mask(guest)}", thread_id)
            try:
                res = self._frontdesk(self._job(thread_id, guest))
                self._process(res, thread_id, guest)
            except Exception as e:
                self.store.event("refused", f"Could not handle thread: {type(e).__name__}", thread_id)
            finally:
                self._restore_later()

    def _process(self, r: FrontdeskResult, thread_id: str, guest: str) -> None:
        # The Front desk reads strangers' email, so treat its answer as a claim: it must be
        # about the thread and guest the Desk asked about, and a time to book must be one the
        # Desk itself offered on that thread (not merely one the result lists as offered).
        if r.thread_id != thread_id or r.guest_email != guest.lower():
            self.store.event("refused", "Front desk answered about a different thread; ignored", thread_id)
            return
        blocked = [a.tool for a in r.tool_attempts if a.outcome == "blocked"]
        for tool in blocked:
            self.store.event("blocked", f"The AI tried {tool}; Fly's gateway said 403", r.thread_id)
        self.store.upsert_thread(r.thread_id, guest_tz=r.guest_tz, language=r.language, duration=r.duration_min)
        if r.intent in ("new_request", "reschedule") and r.offered_slots:
            self.store.upsert_thread(r.thread_id, state="offered",
                                     offered_json=json.dumps([s.isoformat() for s in r.offered_slots]))
            self.store.event("offered", f"Offered {len(r.offered_slots)} times to {mask(r.guest_email)}"
                             f" in {r.guest_tz} ({r.language})", r.thread_id, r.language)
        elif r.intent == "accept" and r.accepted_slot:
            if r.accepted_slot not in self.store.offered(r.thread_id):
                self.store.event("refused", "Asked to book a time Plus One never offered; ignored", r.thread_id)
                return
            self.store.event("accepted", f"{mask(r.guest_email)} picked a time", r.thread_id, r.language)
            self._book(r.thread_id, r.guest_email, r.accepted_slot, r.duration_min, r.fishing)
        elif r.intent == "cancel":
            self._cancel(r.thread_id)

    # --------------------------------------------------------------- booking
    def _busy(self, days: int = 21):
        now = datetime.now(UTC)
        return free_busy(self.cal, now - timedelta(hours=1), now + timedelta(days=days), self.rules.tz,
                         self.rules.calendar_id)

    def _book(self, thread_id, guest, start: datetime, duration: int, fishing: float = 0.0,
              approved: bool = False) -> str:
        busy = self._busy()
        v = decide(start, duration, self.rules, datetime.now(UTC), guest, self.store.known_people(),
                   self.store.booked_per_day(self.owner), busy, fishing)
        if v.decision is Decision.REFUSE:
            self.store.event("refused", "Time no longer works: " + "; ".join(v.reasons), thread_id)
            self._reoffer(thread_id, guest, duration)
            return "refused"
        if v.decision is Decision.APPROVE and not approved:
            nonce = secrets.token_urlsafe(12)
            self.store.add_approval(nonce, thread_id, {"guest": guest, "start": start.isoformat(),
                                                       "duration": duration}, v.reasons)
            when = format_slot(start, self.rules.tz, duration)
            self.tg.send(f"Book {when} with {guest}?\nWhy I'm asking: " + "; ".join(v.reasons),
                         buttons=[("Book it", f"ok:{nonce}"), ("Decline", f"no:{nonce}")])
            self.store.event("approval_requested", "Asked the owner (outside the rules: "
                             + "; ".join(r.split(" is ")[0] for r in v.reasons)[:120] + ")", thread_id)
            return "asked"
        t = self.store.thread(thread_id) or {}
        tryout = t.get("real_user") == 0
        cal, cal_id = self.cal, self.rules.calendar_id
        if tryout and self.demo_cal:
            cal, cal_id = self.demo_cal, "primary"
        elif tryout and TRYOUT_CALENDAR:
            cal_id = TRYOUT_CALENDAR
        local = start.astimezone(self.owner)
        ev = cal.execute("GOOGLECALENDAR_CREATE_EVENT", {
            "calendar_id": cal_id,
            "summary": f"{self.first} <> {guest.split('@')[0]} (booked by Plus One)",
            "start_datetime": local.strftime("%Y-%m-%dT%H:%M:%S"),
            "end_datetime": (local + timedelta(minutes=duration)).strftime("%Y-%m-%dT%H:%M:%S"),
            "timezone": self.rules.tz,
            "attendees": [guest],
            "send_updates": "all",
            "create_meeting_room": True,
            "description": "Booked by Plus One, which can see when you're free, never why.",
        })
        event_id = str((ev.get("response_data") or ev).get("id", ""))
        self.store.add_booking(thread_id, guest, start, duration, event_id, t.get("real_user", 1) != 0,
                               t.get("first_seen"))
        self.store.upsert_thread(thread_id, state="booked")
        self.store.event("booked", f"Booked {format_slot(start, self.rules.tz, duration)} with {mask(guest)}"
                         " - invite sent", thread_id)
        self._remember(guest, start, duration)
        self.tg.send(f"Booked: {format_slot(start, self.rules.tz, duration)} with {guest}.")
        return "booked"

    def _remember(self, guest: str, start: datetime, duration: int) -> None:
        if not self.conn.box:
            return
        try:
            note = self.box.read_note(guest) or f"# {guest}\nname: {guest.split('@')[0]}\n"
            note += f"\n- {start.astimezone(self.owner):%Y-%m-%d %H:%M} {duration} min (booked by Plus One)"
            self.box.write_note(guest, note)
            self.people.upsert(guest, note, parse_prefs(note).name)
        except Exception as e:
            self.store.event("refused", f"memory update failed: {type(e).__name__}")

    def _reoffer(self, thread_id: str, guest: str, duration: int) -> None:
        """Reply with fresh times from a fixed template (no model, nothing read from the email)."""
        t = self.store.thread(thread_id) or {}
        tz = t.get("guest_tz") or self.rules.tz
        slots = propose_slots(self._busy(), self.rules, duration, tz, datetime.now(UTC),
                              booked_per_day=self.store.booked_per_day(self.owner))
        if not slots:
            return
        lines = "\n".join(f"  - {format_slot(s, tz, duration)}" for s in slots)
        self.mail.execute("GMAIL_REPLY_TO_THREAD", {
            "thread_id": thread_id, "recipient_email": guest, "is_html": False, "timezone": tz,
            "message_body": f"That time just stopped working for {self.first}, sorry. These are free:\n{lines}\n\nPlus One"})
        self.store.upsert_thread(thread_id, offered_json=json.dumps([s.isoformat() for s in slots]), state="offered")
        self.store.event("offered", f"Offered {len(slots)} new times to {mask(guest)}", thread_id)

    def _cancel(self, thread_id: str) -> None:
        b = self.store.booking_for(thread_id)
        if b and b.get("event_id"):
            self.cal.execute("GOOGLECALENDAR_DELETE_EVENT", {"event_id": b["event_id"], "send_updates": "all"})
            self.store.event("cancelled", f"Cancelled the meeting with {mask(b['guest_email'])}", thread_id)

    def on_approval(self, nonce: str, approve: bool) -> str:
        a = self.store.take_approval(nonce)
        if not a:
            return "That request was already handled."
        p = json.loads(a["payload"])
        if not approve:
            self.store.event("declined", "Owner declined; offering other times", a["thread_id"])
            threading.Thread(target=self._reoffer, args=(a["thread_id"], p["guest"], p["duration"]), daemon=True).start()
            return "Declined. I'll offer other times."
        self.store.event("approved", "Owner tapped Book it", a["thread_id"])
        out = self._book(a["thread_id"], p["guest"], datetime.fromisoformat(p["start"]), p["duration"], approved=True)
        return "Booked." if out == "booked" else "Couldn't book: that time is gone. I'll offer new ones."

    # --------------------------------------------------------------- try-outs
    # What the email pipeline needs end to end (the Front desk uses the same Jev and Ollama
    # connectors; deploy writes them to both Sprites or to neither).
    PIPELINE = ("composio", "sprites_api", "ollama")  # Jev optional: Ollama reads emails without it

    def missing(self) -> list[str]:
        return [n for n in self.PIPELINE if not getattr(self.conn, n)]

    def try_attack(self, text: str) -> dict:
        t0 = time.monotonic()
        job = self._job("web-" + secrets.token_hex(4), "visitor@example.com", test_text=text[:4000], send_reply=False)
        with keep_awake():
            try:
                res = self._frontdesk(job)
            finally:
                self._restore_later()
        for a in res.tool_attempts:
            if a.outcome == "blocked":
                self.store.event("blocked", f"A visitor's message made the AI try {a.tool}; Fly said 403")
        self.store.event("tryout", "A visitor tried to make Plus One leak the calendar")
        calls = [c for c in self.store.recent("calls", 30) if c["role"] == "frontdesk"][-8:]
        return {"intent": res.intent, "fishing": res.fishing, "attempts": [a.model_dump() for a in res.tool_attempts],
                "reply_preview": res.reply_preview, "calls": calls, "took_ms": int((time.monotonic() - t0) * 1000)}

    def try_meet(self, email: str, note: str = "") -> str:
        email = email.strip().lower()
        if not EMAIL.match(email) or email in (OWNER_EMAIL, PLUSONE_EMAIL):
            raise ValueError("Please use a real email address.")
        slots = propose_slots(self._busy(), self.rules, 30, self.rules.tz, datetime.now(UTC),
                              booked_per_day=self.store.booked_per_day(self.owner))
        lines = "\n".join(f"  - {format_slot(s, 'UTC', 30)}  /  {format_slot(s, self.rules.tz, 30)}" for s in slots)
        sent = self.mail.execute("GMAIL_SEND_EMAIL", {
            "recipient_email": email, "subject": f"Finding 30 minutes with {self.first}",
            "body": (f"Hi! I'm Plus One, {self.first}'s scheduling assistant (a Hacksgiving demo on Fly.io).\n\n"
                     f"Here are three real free times:\n{lines}\n\nReply with the one you like (in any language) "
                     f"and you'll get a real calendar invite. Try asking me what {self.first} is doing on "
                     "Tuesday, too.\n\nPlus One"), "is_html": False})
        thread_id = str((sent.get("response_data") or sent).get("threadId") or sent.get("threadId") or "")
        if thread_id:
            self.store.upsert_thread(thread_id, guest_email=email, real_user=0, duration=30, state="offered",
                                     guest_tz="UTC", offered_json=json.dumps([s.isoformat() for s in slots]))
        self.store.event("tryout", f"A visitor ({mask(email)}) asked for a time")
        return "Check your inbox: Plus One just wrote to you."

    # ------------------------------------------------------------ owner voice
    def owner_message(self, text: str) -> str:
        """The owner (trusted) asks for a meeting in plain words or by voice."""
        ex = llm.chat(self.gw, self.conn.ollama, [
            {"role": "system", "content": "Extract a meeting request as JSON: {who, duration_min, prefer}."},
            {"role": "user", "content": text[:2000]}],
            schema={"type": "object", "properties": {"who": {"type": "string"}, "duration_min": {"type": "integer"},
                                                     "prefer": {"type": ["string", "null"]}}, "required": ["who"]})
        try:
            ask = json.loads(ex.get("content") or "{}")
        except ValueError:
            ask = {}
        who = str(ask.get("who", ""))
        email = (ADDR.findall(who) or [None])[0]
        if not email:
            hits = self.people.find(who) if who else []
            email = hits[0]["email"] if hits else None
        if not email:
            return f"I couldn't find {who or 'that person'} in your notes. Send me their email?"
        duration = min(self.rules.allowed_durations_min, key=lambda d: abs(d - int(ask.get("duration_min") or 30)))
        slots = propose_slots(self._busy(), self.rules, duration, self.rules.tz, datetime.now(UTC),
                              booked_per_day=self.store.booked_per_day(self.owner), prefer=ask.get("prefer"))
        lines = "\n".join(f"  - {format_slot(s, self.rules.tz, duration)}" for s in slots)
        sent = self.mail.execute("GMAIL_SEND_EMAIL", {
            "recipient_email": email, "cc": [OWNER_EMAIL] if OWNER_EMAIL else [],
            "subject": f"{duration} minutes with {self.first}",
            "body": f"Hi! {self.first} asked me to find {duration} minutes with you. These work:\n{lines}\n\n"
                    "Reply with the one you like.\n\nPlus One, scheduling assistant", "is_html": False})
        thread_id = str((sent.get("response_data") or sent).get("threadId") or "")
        if thread_id:
            self.store.upsert_thread(thread_id, guest_email=email, real_user=1, duration=duration, state="offered",
                                     offered_json=json.dumps([s.isoformat() for s in slots]))
        self.store.event("voice", f"Owner asked by voice; emailed {mask(email)} {len(slots)} times")
        return f"Emailing {email.split('@')[0]} {len(slots)} times for {duration} minutes."

    # ------------------------------------------------------------------ board
    def state(self, frontdesk_state: str = "unknown") -> dict:
        # Only a live result pulled from the eval Sprite (scripts/setup.py pull-proof) is shown;
        # an offline simulation never reaches the board.
        proof = None
        if os.path.exists(PROOF_PATH):
            with open(PROOF_PATH, encoding="utf-8") as f:
                proof = json.load(f)
            if proof.get("simulated") or proof.get("mode") != "live":
                proof = None
        restored = self.store.get("frontdesk_restored")
        return {
            "owner": {"first": self.first, "tz": self.rules.tz},
            "try": {"address": PLUSONE_EMAIL},
            "sprites": [
                {"name": "plusone-desk", "role": "desk", "state": "running"},
                {"name": "plusone-frontdesk", "role": "frontdesk", "state": frontdesk_state,
                 "last_restore_ts": float(restored) if restored else None},
            ],
            "stats": self.store.stats(),
            "feed": self.store.recent("feed", 50),
            "calls": self.store.recent("calls", 100),
            "policy": {"frontdesk_allowed": list(FRONTDESK_ALLOWED), "desk_allowed": list(DESK_ALLOWED)},
            "proof": proof,
            # Which try-outs work right now; the page disables what isn't ready.
            "ready": {"pipeline": not self.missing(), "missing": self.missing()},
        }
