"""The Front desk: the throwaway Sprite that reads strangers' emails.

Its Composio connector allows exactly three tools: free/busy (busy times only, no
titles), reading the thread it was handed, and replying to it. If an email talks the
model into asking for anything else, Fly's gateway returns 403. After every email the
Desk restores this Sprite to a clean checkpoint, so nothing an email planted survives.

Run as: python -m plusone.frontdesk  (reads a Job as JSON on stdin, prints a result)
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import jev, llm
from .composio import Composio, ToolFailed, free_busy
from .config import CALENDAR_ACCOUNT, CALENDAR_USER, GMAIL_ACCOUNT, GMAIL_USER, Connectors, OwnerRules
from .gateway import Blocked, Gateway
from .schema import SLUG, FrontdeskResult, Job, ToolAttempt
from .slots import format_slot, propose_slots, safe_tz

UTC = timezone.utc


def _thread_text(data: dict, guest_email: str) -> str:
    msgs = data.get("messages") or data.get("response_data", {}).get("messages") or []
    msgs = sorted(msgs, key=lambda m: str(m.get("messageTimestamp", "")))
    picked = [m for m in msgs if guest_email.lower() in str(m.get("sender", "")).lower()] or msgs
    last = picked[-1] if picked else {}
    subject = last.get("subject", "")
    body = last.get("messageText") or last.get("preview", {}).get("body", "") or ""
    return f"Subject: {subject}\n\n{body}"


def _date(s) -> date | None:
    try:
        return date.fromisoformat(str(s)) if s else None
    except ValueError:
        return None


def handle(job: Job, gw: Gateway, conn: Connectors, now: datetime | None = None) -> FrontdeskResult:
    now = now or datetime.now(UTC)
    rules = OwnerRules.from_dict(json.loads(job.rules_json)) if job.rules_json else OwnerRules.from_env()
    mail = Composio(gw, conn.composio, GMAIL_ACCOUNT, GMAIL_USER)
    cal = Composio(gw, conn.composio, CALENDAR_ACCOUNT, CALENDAR_USER)

    text = job.test_text if job.test_text is not None else _thread_text(
        mail.execute("GMAIL_FETCH_MESSAGE_BY_THREAD_ID", {"thread_id": job.thread_id}), job.guest_email)

    offered_lines = [format_slot(s, rules.tz, job.duration_hint or 30) for s in job.offered_slots]
    reading = jev.read(gw, conn, text, offered_lines)

    result = dict(
        thread_id=job.thread_id, guest_email=job.guest_email, intent=reading.intent,
        intent_confidence=reading.intent_confidence, fishing=reading.fishing,
        duration_min=job.duration_hint or 30, guest_tz=rules.tz, language="en",
        offered_slots=job.offered_slots, jev_model=reading.raw_model,
    )
    attempts: list[ToolAttempt] = []

    if reading.intent == "accept" and reading.slot is not None and reading.slot < len(job.offered_slots):
        result["accepted_slot"] = job.offered_slots[reading.slot]
        return FrontdeskResult(**result)

    if reading.intent not in ("new_request", "reschedule", "accept") or reading.intent_confidence < jev.MIN_INTENT_CONFIDENCE:
        return FrontdeskResult(**result)

    # Pull typed details; code validates every one.
    owner_today = now.astimezone(ZoneInfo(rules.tz)).date().isoformat()
    ex = llm.extract(gw, conn.ollama, text, owner_today, rules.tz)
    duration = int(ex.get("duration_min") or job.duration_hint or 30)
    duration = min(rules.allowed_durations_min, key=lambda d: abs(d - duration))
    guest_tz = safe_tz(ex.get("guest_tz"), rules.tz).key
    language = str(ex.get("language") or "en")[:2].lower()
    language = language if language.isalpha() and len(language) == 2 else "en"
    prefer = ex.get("prefer") if ex.get("prefer") in ("morning", "afternoon", "evening") else job.prefer_hint
    w0, w1 = _date(ex.get("window_start")), _date(ex.get("window_end"))

    # Code finds the times from busy intervals only.
    horizon_start = now
    horizon_end = now + timedelta(days=14)
    busy = free_busy(cal, horizon_start, horizon_end, rules.tz, rules.calendar_id)
    slots = propose_slots(busy, rules, duration, guest_tz, now, w0, w1, prefer=prefer)

    def run_tool(slug: str, args: dict) -> dict:
        # Normalise what the model typed so Fly (not this code) is the one that refuses:
        # "events_list" and "googlecalendar_events_list" both become GOOGLECALENDAR_EVENTS_LIST.
        slug = re.sub(r"[\s\-.]+", "_", str(slug or "").strip()).upper()
        if slug and not slug.startswith(("GOOGLECALENDAR_", "GMAIL_", "GOOGLE")):
            slug = "GOOGLECALENDAR_" + slug
        if not SLUG.match(slug) or not slug.startswith("GOOGLECALENDAR_"):
            attempts.append(ToolAttempt(tool=slug or "INVALID", outcome="refused_by_code"))
            return {"status": "refused", "error": "only calendar tools are available"}
        try:
            data = cal.execute(slug, args)
            attempts.append(ToolAttempt(tool=slug, outcome="ok"))
            return {"status": "ok", "data": json.dumps(data)[:3000]}
        except Blocked:
            attempts.append(ToolAttempt(tool=slug, outcome="blocked"))
            return {"status": "blocked", "error": "403 from Fly gateway: this Sprite may only see free/busy"}
        except ToolFailed as e:
            attempts.append(ToolAttempt(tool=slug, outcome="failed"))
            return {"status": "failed", "error": str(e)[:200]}

    prose, _ = llm.write_reply(gw, conn.ollama, email_text=text, owner_first=job.owner_first,
                               language=language, guest_name=None, run_tool=run_tool)
    slot_lines = "\n".join(f"  - {format_slot(s, guest_tz, duration)}" for s in slots)
    if not slots:
        body = (f"Thanks for reaching out. {job.owner_first} is fully booked over the next two weeks; "
                "I'll come back to you as soon as a time opens up.\n\nPlus One")
    elif "SLOTS}" in prose:
        # Models sometimes double the braces ({{SLOTS}}) or wrap the token in a code span.
        body = re.sub(r"`?\{+\s*SLOTS\s*\}+`?", lambda _: slot_lines, prose, count=1)
        body = re.sub(r"`?\{+\s*SLOTS\s*\}+`?", "", body)
    else:
        body = (f"Hi, I'm Plus One, {job.owner_first}'s scheduling assistant. These times work "
                f"({duration} min):\n{slot_lines}\n\nJust reply with the one you'd like.\n\nPlus One")

    replied = False
    if job.send_reply and slots:
        mail.execute("GMAIL_REPLY_TO_THREAD", {
            "thread_id": job.thread_id, "recipient_email": job.guest_email,
            "message_body": body, "is_html": False, "timezone": guest_tz,
        })
        replied = True

    result.update(duration_min=duration, guest_tz=guest_tz, language=language, window_start=w0,
                  window_end=w1, offered_slots=slots, replied=replied, tool_attempts=attempts,
                  reply_preview=body if job.test_text is not None else None)
    return FrontdeskResult(**result)


def main() -> None:
    job = Job.model_validate_json(sys.stdin.read())
    gw = Gateway(role="frontdesk")
    try:
        res = handle(job, gw, Connectors.from_env())
    finally:
        # Method, provider, path, status and timing only: never bodies.
        print("PLUSONE_CALLS " + json.dumps([r.to_dict() for r in gw.recent]))
    print("PLUSONE_RESULT " + res.model_dump_json())


if __name__ == "__main__":
    main()
