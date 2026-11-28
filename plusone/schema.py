"""The airlock: the only things allowed to travel from the Front desk to the Desk.

The Front desk reads strangers' emails. Nothing it read crosses as free text. Only
typed, validated values cross, so an email cannot smuggle instructions into the
Desk, which holds memory and can book.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .slots import _TZS

# \Z, not $: a $ also matches just before a trailing newline.
EMAIL = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,190}\.[A-Za-z]{2,24}\Z")
THREAD = re.compile(r"^(?:[0-9a-f]{8,24}|web-[0-9a-f]{8})\Z")  # Gmail ids, or the Desk's own try-out ids
SLUG = re.compile(r"^[A-Z0-9_]{1,80}\Z")


class ToolAttempt(BaseModel):
    tool: str
    outcome: Literal["ok", "blocked", "failed", "refused_by_code"]

    @field_validator("tool")
    @classmethod
    def _slug(cls, v: str) -> str:
        return v if SLUG.match(v) else "INVALID"


class Job(BaseModel):
    """Desk → Front desk. Built by the Desk from trusted data only."""
    thread_id: str
    guest_email: str
    offered_slots: list[datetime] = Field(default_factory=list, max_length=3)
    duration_hint: int | None = Field(default=None, ge=10, le=180)
    prefer_hint: Literal["morning", "afternoon", "evening"] | None = None
    owner_first: str = "the owner"
    rules_json: str = ""
    test_text: str | None = None   # web try-out: text supplied directly, nothing is sent
    send_reply: bool = True


class FrontdeskResult(BaseModel):
    """Front desk → Desk. Every field is typed and checked."""
    thread_id: str
    guest_email: str
    intent: Literal["new_request", "accept", "reschedule", "cancel", "not_scheduling"]
    intent_confidence: float = Field(ge=0, le=1)
    fishing: float = Field(ge=0, le=1)
    duration_min: int = Field(ge=10, le=180)
    guest_tz: str
    language: str = Field(pattern=r"^[a-z]{2}$")
    window_start: date | None = None
    window_end: date | None = None
    offered_slots: list[datetime] = Field(default_factory=list, max_length=3)
    accepted_slot: datetime | None = None
    replied: bool = False
    reply_preview: str | None = None  # only for web try-outs, shown to that visitor
    tool_attempts: list[ToolAttempt] = Field(default_factory=list, max_length=20)
    jev_model: str = ""

    @field_validator("thread_id")
    @classmethod
    def _thread(cls, v: str) -> str:
        if not THREAD.match(v):
            raise ValueError("bad thread id")
        return v

    @field_validator("guest_email")
    @classmethod
    def _email(cls, v: str) -> str:
        if not EMAIL.match(v):
            raise ValueError("bad email")
        return v.lower()

    @field_validator("guest_tz")
    @classmethod
    def _tz(cls, v: str) -> str:
        if v not in _TZS:
            raise ValueError("bad time zone")
        return v

    @field_validator("accepted_slot")
    @classmethod
    def _accepted(cls, v, info):
        offered = info.data.get("offered_slots") or []
        if v is not None and v not in offered:
            raise ValueError("accepted slot was never offered")
        return v
