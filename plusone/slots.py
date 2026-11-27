"""Find meeting times from busy intervals. Pure code, no model.

The model never invents a time. Every time Plus One offers is computed here from
the owner's busy intervals (which carry no titles) and the owner's rules.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from .config import OwnerRules

UTC = timezone.utc
_TZS = available_timezones()


@dataclass(frozen=True)
class Interval:
    start: datetime  # timezone-aware
    end: datetime

    def overlaps(self, other: "Interval") -> bool:
        return self.start < other.end and other.start < self.end


def safe_tz(name: str | None, fallback: str) -> ZoneInfo:
    """Return a real IANA zone; anything else falls back. Never trust a model's string."""
    if name and name in _TZS:
        try:
            return ZoneInfo(name)
        except ZoneInfoNotFoundError:
            pass
    return ZoneInfo(fallback)


def merge(busy: list[Interval]) -> list[Interval]:
    out: list[Interval] = []
    for iv in sorted(busy, key=lambda i: i.start):
        if out and iv.start <= out[-1].end:
            if iv.end > out[-1].end:
                out[-1] = Interval(out[-1].start, iv.end)
        else:
            out.append(iv)
    return out


def is_free(busy: list[Interval], start: datetime, duration_min: int, buffer_min: int = 0) -> bool:
    want = Interval(start - timedelta(minutes=buffer_min),
                    start + timedelta(minutes=duration_min + buffer_min))
    return not any(want.overlaps(b) for b in busy)


def _within(local: datetime, start: time, end: time, duration_min: int) -> bool:
    finish = local + timedelta(minutes=duration_min)
    return local.time() >= start and finish.date() == local.date() and finish.time() <= end


def propose_slots(
    busy: list[Interval],
    rules: OwnerRules,
    duration_min: int,
    guest_tz: str | None,
    now: datetime,
    window_start: date | None = None,
    window_end: date | None = None,
    booked_per_day: dict[date, int] | None = None,
    prefer: str | None = None,
    count: int = 3,
    step_min: int = 30,
) -> list[datetime]:
    """Return up to `count` UTC start times, on different days where possible."""
    owner = ZoneInfo(rules.tz)
    guest = safe_tz(guest_tz, rules.tz)
    busy = merge(busy)
    booked_per_day = booked_per_day or {}
    earliest = now + timedelta(hours=rules.min_notice_hours)

    first = window_start or (now.astimezone(owner) + timedelta(days=1)).date()
    first = max(first, earliest.astimezone(owner).date())
    last = window_end or first + timedelta(days=9)
    if last < first:
        last = first + timedelta(days=6)

    target_hour = {"morning": 10.0, "afternoon": 15.0, "evening": 18.0}.get(prefer or "", 11.0)
    per_day: list[list[tuple[float, datetime]]] = []
    d = first
    while d <= last:
        if d.weekday() in rules.workdays and booked_per_day.get(d, 0) < rules.max_per_day:
            cands: list[tuple[float, datetime]] = []
            t = datetime.combine(d, rules.day_start, owner)
            while True:
                if not _within(t, rules.day_start, rules.day_end, duration_min):
                    break
                start_utc = t.astimezone(UTC)
                g = t.astimezone(guest)
                if (start_utc >= earliest
                        and _within(g, rules.guest_day_start, rules.guest_day_end, duration_min)
                        and is_free(busy, start_utc, duration_min, rules.buffer_min)):
                    score = abs(g.hour + g.minute / 60 - target_hour)
                    cands.append((score, start_utc))
                t += timedelta(minutes=step_min)
            if cands:
                per_day.append(sorted(cands))
        d += timedelta(days=1)

    picked = [day[0][1] for day in per_day[:count]]
    if len(picked) < count:  # fewer days than slots: add second picks, 2 h apart
        for day in per_day:
            for _, s in day[1:]:
                if len(picked) >= count:
                    break
                if all(abs((s - p).total_seconds()) >= 7200 for p in picked):
                    picked.append(s)
    return sorted(picked)[:count]


def format_slot(start_utc: datetime, tz_name: str, duration_min: int) -> str:
    """Deterministic, unambiguous rendering, e.g. 'Wed 3 Dec, 15:30-16:00 (Europe/Berlin)'."""
    z = ZoneInfo(tz_name)
    s = start_utc.astimezone(z)
    e = s + timedelta(minutes=duration_min)
    return f"{s:%a} {s.day} {s:%b}, {s:%H:%M}-{e:%H:%M} ({tz_name})"
