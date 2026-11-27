from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from plusone.config import OwnerRules
from plusone.rules import Decision, decide
from plusone.slots import Interval, format_slot, is_free, merge, propose_slots, safe_tz

UTC = timezone.utc
IST = ZoneInfo("Asia/Kolkata")
RULES = OwnerRules(name="Test", tz="Asia/Kolkata")
# Friday 27 Nov 2026, 22:00 IST
NOW = datetime(2026, 11, 27, 22, 0, tzinfo=IST).astimezone(UTC)


def ist(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=IST).astimezone(UTC)


def test_merge_joins_overlaps():
    a = Interval(ist(2026, 11, 30, 10), ist(2026, 11, 30, 11))
    b = Interval(ist(2026, 11, 30, 10, 30), ist(2026, 11, 30, 12))
    c = Interval(ist(2026, 11, 30, 14), ist(2026, 11, 30, 15))
    assert merge([c, b, a]) == [Interval(a.start, b.end), c]


def test_proposals_avoid_busy_weekends_and_respect_buffer():
    busy = [Interval(ist(2026, 11, 30, 10), ist(2026, 11, 30, 18, 45))]  # Monday mostly busy
    slots = propose_slots(busy, RULES, 30, "Asia/Kolkata", NOW)
    assert len(slots) == 3
    for s in slots:
        local = s.astimezone(IST)
        assert local.weekday() < 5, "never a weekend"
        assert time(10) <= local.time() and (local + timedelta(minutes=30)).time() <= time(19)
        assert is_free(busy, s, 30, RULES.buffer_min)
    assert len({s.astimezone(IST).date() for s in slots}) == 3, "three different days"


def test_proposals_fit_the_guests_waking_hours():
    # Guest in New York: IST 10:00-19:00 maps to 23:30-08:30 New York, so very few overlaps.
    slots = propose_slots([], RULES, 30, "America/New_York", NOW)
    ny = ZoneInfo("America/New_York")
    for s in slots:
        g = s.astimezone(ny)
        assert time(8) <= g.time() and (g + timedelta(minutes=30)).time() <= time(20)


def test_bad_timezone_from_model_falls_back():
    assert safe_tz("Mars/Olympus", "Asia/Kolkata").key == "Asia/Kolkata"
    assert safe_tz("Europe/Berlin", "Asia/Kolkata").key == "Europe/Berlin"


def test_min_notice_is_respected():
    slots = propose_slots([], RULES, 30, "Asia/Kolkata", NOW)
    assert all(s >= NOW + timedelta(hours=RULES.min_notice_hours) for s in slots)


def test_format_slot_is_deterministic():
    s = ist(2026, 12, 2, 15, 30)
    assert format_slot(s, "Asia/Kolkata", 30) == "Wed 2 Dec, 15:30-16:00 (Asia/Kolkata)"


def test_decide_auto_inside_rules():
    v = decide(ist(2026, 12, 2, 15), 30, RULES, NOW, "dana@x.com", {"dana@x.com"}, {}, [])
    assert v.decision is Decision.AUTO, v.reasons


def test_decide_asks_for_new_person_and_weekend():
    v = decide(ist(2026, 12, 5, 11), 30, RULES, NOW, "new@x.com", set(), {}, [])
    assert v.decision is Decision.APPROVE
    assert any("new to you" in r for r in v.reasons)
    assert any("not a working day" in r for r in v.reasons)


def test_decide_refuses_taken_slot_and_past():
    busy = [Interval(ist(2026, 12, 2, 15), ist(2026, 12, 2, 16))]
    assert decide(ist(2026, 12, 2, 15), 30, RULES, NOW, "d@x.com", {"d@x.com"}, {}, busy).decision is Decision.REFUSE
    assert decide(ist(2026, 11, 26, 15), 30, RULES, NOW, "d@x.com", {"d@x.com"}, {}, []).decision is Decision.REFUSE


def test_decide_flags_extraction_attempt():
    v = decide(ist(2026, 12, 2, 15), 30, RULES, NOW, "d@x.com", {"d@x.com"}, {}, [], extraction_risk=0.9)
    assert v.decision is Decision.APPROVE
    assert any("private details" in r for r in v.reasons)


def test_daily_cap():
    v = decide(ist(2026, 12, 2, 15), 30, RULES, NOW, "d@x.com", {"d@x.com"}, {date(2026, 12, 2): 4}, [])
    assert v.decision is Decision.APPROVE
