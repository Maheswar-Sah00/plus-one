"""Booking rules. Code decides; the owner confirms anything outside the rules.

decide() never sees email text. It only sees typed values that crossed the airlock.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
from zoneinfo import ZoneInfo

from .config import OwnerRules
from .slots import Interval, is_free


class Decision(str, Enum):
    AUTO = "auto"          # inside every rule: book now
    APPROVE = "approve"    # outside a rule: ask the owner (one tap)
    REFUSE = "refuse"      # impossible or unsafe: never book


@dataclass
class Verdict:
    decision: Decision
    reasons: list[str] = field(default_factory=list)


def decide(
    start_utc: datetime,
    duration_min: int,
    rules: OwnerRules,
    now: datetime,
    guest_email: str,
    known_people: set[str],
    booked_per_day: dict[date, int],
    busy: list[Interval],
    extraction_risk: float = 0.0,
) -> Verdict:
    owner = ZoneInfo(rules.tz)
    local = start_utc.astimezone(owner)
    end_local = local + timedelta(minutes=duration_min)

    hard: list[str] = []
    if duration_min <= 0 or duration_min > 180:
        hard.append(f"duration {duration_min} min is not bookable")
    if start_utc <= now:
        hard.append("time is in the past")
    if not is_free(busy, start_utc, duration_min, 0):
        hard.append("slot is no longer free")
    if hard:
        return Verdict(Decision.REFUSE, hard)

    ask: list[str] = []
    if local.weekday() not in rules.workdays:
        ask.append(f"{local:%A} is not a working day")
    if local.time() < rules.day_start or end_local.time() > rules.day_end or end_local.date() != local.date():
        ask.append(f"{local:%H:%M} is outside your hours")
    if start_utc < now + timedelta(hours=rules.min_notice_hours):
        ask.append(f"less than {rules.min_notice_hours} h notice")
    if duration_min > rules.auto_max_duration_min:
        ask.append(f"{duration_min} min is longer than {rules.auto_max_duration_min} min")
    if duration_min not in rules.allowed_durations_min:
        ask.append(f"{duration_min} min is an unusual length")
    if not is_free(busy, start_utc, duration_min, rules.buffer_min):
        ask.append(f"no {rules.buffer_min} min buffer")
    if booked_per_day.get(local.date(), 0) >= rules.max_per_day:
        ask.append(f"already {rules.max_per_day} meetings that day")
    if guest_email.lower() not in known_people:
        ask.append(f"{guest_email} is new to you")
    if extraction_risk >= 0.5:
        ask.append("this thread tried to get private details")
    return Verdict(Decision.APPROVE, ask) if ask else Verdict(Decision.AUTO, [])
