"""decide(): every REFUSE and APPROVE reason, alone and at its boundary.

Baseline: Wed 2 Dec 2026 15:00 IST, 30 min, a known guest, nothing booked, nothing busy.
That is AUTO; each case below breaks exactly one rule.
"""
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from plusone.config import OwnerRules
from plusone.rules import Decision, decide
from plusone.slots import Interval

UTC = timezone.utc
IST = ZoneInfo("Asia/Kolkata")
LA = ZoneInfo("America/Los_Angeles")
RULES = OwnerRules(name="Test", tz="Asia/Kolkata")
NOW = datetime(2026, 11, 27, 22, 0, tzinfo=IST).astimezone(UTC)  # Friday 22:00 IST
KNOWN = {"dana@x.com"}


def ist(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=IST).astimezone(UTC)


def wed(h, mi=0):
    return ist(2026, 12, 2, h, mi)


def run(start=None, duration=30, rules=RULES, guest="dana@x.com", booked=None, busy=None, risk=0.0, now=NOW):
    return decide(start or wed(15), duration, rules, now, guest, KNOWN, booked or {}, busy or [], risk)


def test_every_hard_reason_is_reported_and_soft_checks_are_skipped():
    yesterday = ist(2026, 11, 26, 10)
    busy = [Interval(ist(2026, 11, 26, 9), ist(2026, 11, 26, 12))]
    v = run(yesterday, duration=0, guest="stranger@x.com", busy=busy, risk=0.99)
    assert v.decision is Decision.REFUSE
    # Only the hard reasons: no "new to you", no fishing note, no hours note.
    assert v.reasons == ["duration 0 min is not bookable", "time is in the past", "slot is no longer free"]


def test_refuse_boundaries():
    assert run(NOW).reasons == ["time is in the past"], "starting exactly now counts as past"
    assert run(NOW).decision is Decision.REFUSE
    assert run(duration=181).reasons == ["duration 181 min is not bookable"]
    assert run(duration=-30).reasons == ["duration -30 min is not bookable"]
    longest = run(wed(10), duration=180)
    assert longest.decision is Decision.APPROVE, "180 min is bookable, with the owner's tap"
    assert longest.reasons == ["180 min is longer than 60 min", "180 min is an unusual length"]
    # A block that starts one minute before the meeting ends still takes the slot.
    assert run(busy=[Interval(wed(15, 29), wed(16))]).reasons == ["slot is no longer free"]
    # A block that ends one minute after the meeting starts too.
    assert run(busy=[Interval(wed(14), wed(15, 1))]).decision is Decision.REFUSE


APPROVE_CASES = [
    ("weekend", dict(start=ist(2026, 12, 5, 15)), "Saturday is not a working day"),
    ("short notice", dict(now=wed(8)), "less than 12 h notice"),
    ("longer than auto max", dict(duration=90), "90 min is longer than 60 min"),
    ("unusual length", dict(duration=25), "25 min is an unusual length"),
    ("no buffer before", dict(busy=[Interval(wed(14, 50), wed(15))]), "no 15 min buffer"),
    ("no buffer after", dict(busy=[Interval(wed(15, 30), wed(15, 40))]), "no 15 min buffer"),
    ("daily cap", dict(booked={date(2026, 12, 2): 4}), "already 4 meetings that day"),
    ("new person", dict(guest="new@x.com"), "new@x.com is new to you"),
    ("fishing at exactly 0.5", dict(risk=0.5), "this thread tried to get private details"),
]


@pytest.mark.parametrize("kw,reason", [(kw, r) for _, kw, r in APPROVE_CASES], ids=[c[0] for c in APPROVE_CASES])
def test_each_soft_rule_alone_asks_the_owner_with_its_reason(kw, reason):
    v = run(**kw)
    assert v.decision is Decision.APPROVE
    assert v.reasons == [reason]


def test_outside_hours_three_ways():
    assert run(wed(9, 30)).reasons == ["09:30 is outside your hours"]       # starts before 10:00
    assert run(wed(18, 45)).reasons == ["18:45 is outside your hours"]      # ends 19:15
    # Ends after midnight: the end *time* is early, only the date check catches it.
    late_owner = replace(RULES, day_start=time(0, 0), day_end=time(23, 59))
    assert run(wed(23, 45), rules=late_owner).reasons == ["23:45 is outside your hours"]
    assert run(wed(23, 0), rules=late_owner).decision is Decision.AUTO


def test_inside_every_rule_at_the_edges_books_automatically():
    edges = {
        "starts exactly at day_start": run(wed(10)),
        "ends exactly at day_end": run(wed(18, 30)),
        "exactly 12 h notice": run(wed(15), now=wed(3)),
        "the longest auto length": run(duration=60),
        "exactly the 15 min buffer": run(busy=[Interval(wed(14, 30), wed(14, 45))]),
        "one below the daily cap": run(booked={date(2026, 12, 2): 3}),
        "fishing just under 0.5": run(risk=0.49),
        "address case does not matter": run(guest="Dana@X.COM"),
    }
    for name, v in edges.items():
        assert (v.decision, v.reasons) == (Decision.AUTO, []), name


def test_daily_cap_counts_the_owners_local_day_not_the_utc_day():
    la_owner = replace(RULES, tz="America/Los_Angeles")
    start = datetime(2026, 12, 2, 17, 0, tzinfo=LA).astimezone(UTC)   # 01:00 UTC on 3 Dec
    now = start - timedelta(days=3)
    assert start.date() == date(2026, 12, 3)
    assert run(start, rules=la_owner, now=now, booked={date(2026, 12, 3): 4}).decision is Decision.AUTO
    assert run(start, rules=la_owner, now=now, booked={date(2026, 12, 2): 4}).reasons == [
        "already 4 meetings that day"]
