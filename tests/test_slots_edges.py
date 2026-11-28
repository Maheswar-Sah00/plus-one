"""Edge cases for propose_slots / is_free / merge / safe_tz / format_slot.

The owner is in India (no DST). Guests are placed in zones that leave few or no
overlaps, or that change their clocks inside the search window.
"""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from plusone.config import OwnerRules
from plusone.slots import Interval, format_slot, is_free, merge, propose_slots, safe_tz

UTC = timezone.utc
IST = ZoneInfo("Asia/Kolkata")
NY = ZoneInfo("America/New_York")
BERLIN = ZoneInfo("Europe/Berlin")
RULES = OwnerRules(name="Test", tz="Asia/Kolkata")  # 10:00-19:00 IST, guest 08:00-20:00, 15 min buffer, 12 h notice
NOW = datetime(2026, 11, 27, 22, 0, tzinfo=IST).astimezone(UTC)  # Friday 22:00 IST


def ist(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=IST).astimezone(UTC)


def owner_view(slots):
    return [s.astimezone(IST).strftime("%a %d %b %H:%M") for s in slots]


def days(slots):
    return [s.astimezone(IST).date() for s in slots]


def test_west_coast_guest_has_no_overlap_and_new_york_has_one_slot_a_day():
    # IST 10:00-19:00 is 20:30-05:30 in Los Angeles: never inside the guest's 08:00-20:00.
    assert propose_slots([], RULES, 30, "America/Los_Angeles", NOW) == []
    assert propose_slots([], RULES, 15, "America/Los_Angeles", NOW,
                         window_start=date(2026, 12, 1), window_end=date(2026, 12, 31)) == []
    # New York (EST) overlaps for exactly one 30-min slot a day: 18:30 IST = 08:00 EST.
    ny = propose_slots([], RULES, 30, "America/New_York", NOW)
    assert owner_view(ny) == ["Mon 30 Nov 18:30", "Tue 01 Dec 18:30", "Wed 02 Dec 18:30"]
    assert all(s.astimezone(NY).strftime("%H:%M") == "08:00" for s in ny)
    assert all(s.utcoffset() == timedelta(0) for s in ny), "slots are returned in UTC"
    # An hour can't fit: it would have to start at 18:00 IST = 07:30 in New York.
    assert propose_slots([], RULES, 60, "America/New_York", NOW) == []


def test_us_dst_start_on_8_march_opens_hour_long_slots_for_new_york():
    now = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
    slots = propose_slots([], RULES, 60, "America/New_York", now,
                          window_start=date(2026, 3, 2), window_end=date(2026, 3, 13))
    # 2-6 Mar: New York is UTC-5, so no hour ends by 19:00 IST after 08:00 there.
    # From 9 Mar it is UTC-4: 18:00-19:00 IST is 08:30-09:30 in New York.
    assert days(slots) == [date(2026, 3, 9), date(2026, 3, 10), date(2026, 3, 11)]
    for s in slots:
        g = s.astimezone(NY)
        assert g.utcoffset() == timedelta(hours=-4)
        assert g.strftime("%H:%M") == "08:30"


def test_eu_dst_on_29_march_keeps_the_guests_10am_and_moves_the_owners_time():
    now = datetime(2026, 3, 20, 0, 0, tzinfo=UTC)
    slots = propose_slots([], RULES, 30, "Europe/Berlin", now, prefer="morning",
                          window_start=date(2026, 3, 26), window_end=date(2026, 4, 1))
    assert [s.astimezone(BERLIN).strftime("%a %d %H:%M %Z") for s in slots] == [
        "Thu 26 10:00 CET", "Fri 27 10:00 CET", "Mon 30 10:00 CEST"]
    # Same wall-clock time for the guest, one hour earlier for the owner after the change.
    assert owner_view(slots) == ["Thu 26 Mar 14:30", "Fri 27 Mar 14:30", "Mon 30 Mar 13:30"]
    assert format_slot(slots[2], "Europe/Berlin", 30) == "Mon 30 Mar, 10:00-10:30 (Europe/Berlin)"
    assert format_slot(slots[0], "Europe/Berlin", 30) == "Thu 26 Mar, 10:00-10:30 (Europe/Berlin)"


def test_buffer_pushes_the_offer_past_a_busy_block():
    busy = [Interval(ist(2026, 11, 30, 10), ist(2026, 11, 30, 11))]
    monday = dict(window_start=date(2026, 11, 30), window_end=date(2026, 11, 30))
    with_buffer = propose_slots(busy, RULES, 30, "Asia/Kolkata", NOW, **monday)
    no_buffer = propose_slots(busy, replace(RULES, buffer_min=0), 30, "Asia/Kolkata", NOW, **monday)
    assert owner_view(with_buffer) == ["Mon 30 Nov 11:30", "Mon 30 Nov 13:30", "Mon 30 Nov 15:30"]
    assert owner_view(no_buffer) == ["Mon 30 Nov 11:00", "Mon 30 Nov 13:00", "Mon 30 Nov 15:00"]


def test_interval_edges_touching_is_free_and_merge_joins_touching_blocks():
    b = [Interval(ist(2026, 12, 2, 12), ist(2026, 12, 2, 13))]
    assert is_free(b, ist(2026, 12, 2, 11, 30), 30, 0), "ending as busy starts is fine"
    assert not is_free(b, ist(2026, 12, 2, 11, 30), 30, 1), "one minute of buffer clashes"
    assert is_free(b, ist(2026, 12, 2, 13), 30, 0), "starting as busy ends is fine"
    assert not is_free(b, ist(2026, 12, 2, 13, 10), 30, 15)
    assert is_free(b, ist(2026, 12, 2, 13, 15), 30, 15)
    assert not is_free(b, ist(2026, 12, 2, 12, 15), 15, 0), "entirely inside"
    assert not is_free(b, ist(2026, 12, 2, 11), 180, 0), "swallows the whole block"

    a1 = Interval(ist(2026, 12, 2, 10), ist(2026, 12, 2, 11))
    a2 = Interval(ist(2026, 12, 2, 11), ist(2026, 12, 2, 12))       # touches a1
    inner = Interval(ist(2026, 12, 2, 10, 15), ist(2026, 12, 2, 10, 45))
    later = Interval(ist(2026, 12, 2, 14), ist(2026, 12, 2, 15))
    assert merge([later, inner, a2, a1]) == [Interval(a1.start, a2.end), later]
    assert merge([]) == []


def test_min_notice_sets_the_first_offer_and_the_boundary_is_allowed():
    # NOW + 62 h is Mon 30 Nov 12:00 IST exactly; that start is offered.
    slots = propose_slots([], replace(RULES, min_notice_hours=62), 30, "Asia/Kolkata", NOW)
    assert slots[0] == ist(2026, 11, 30, 12)
    assert all(s >= NOW + timedelta(hours=62) for s in slots)
    # NOW + 72 h is Mon 22:00 IST, after Monday's hours: Monday drops out entirely.
    slots = propose_slots([], replace(RULES, min_notice_hours=72), 30, "Asia/Kolkata", NOW)
    assert days(slots) == [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)]


def test_workdays_decide_which_days_are_offered():
    weekend_owner = replace(RULES, workdays=(5, 6))
    slots = propose_slots([], weekend_owner, 30, "Asia/Kolkata", NOW)
    assert days(slots) == [date(2026, 11, 28), date(2026, 11, 29), date(2026, 12, 5)]


def test_days_at_the_daily_cap_are_skipped():
    booked = {date(2026, 11, 30): 4, date(2026, 12, 1): 9, date(2026, 12, 2): 3}
    slots = propose_slots([], RULES, 30, "Asia/Kolkata", NOW, booked_per_day=booked)
    assert days(slots) == [date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)]


def test_prefer_picks_the_time_of_day_one_slot_per_day():
    expected = {"morning": "10:00", "afternoon": "15:00", "evening": "18:00", None: "11:00", "night": "11:00"}
    for prefer, hhmm in expected.items():
        slots = propose_slots([], RULES, 30, "Asia/Kolkata", NOW, prefer=prefer)
        assert [s.astimezone(IST).strftime("%H:%M") for s in slots] == [hhmm] * 3, prefer
        assert days(slots) == [date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2)], prefer


def test_short_window_fills_up_with_picks_two_hours_apart():
    two_days = propose_slots([], RULES, 30, "Asia/Kolkata", NOW,
                             window_start=date(2026, 12, 2), window_end=date(2026, 12, 3))
    assert owner_view(two_days) == ["Wed 02 Dec 11:00", "Wed 02 Dec 13:00", "Thu 03 Dec 11:00"]
    one_day = propose_slots([], RULES, 30, "Asia/Kolkata", NOW,
                            window_start=date(2026, 12, 2), window_end=date(2026, 12, 2))
    assert owner_view(one_day) == ["Wed 02 Dec 11:00", "Wed 02 Dec 13:00", "Wed 02 Dec 15:00"]


def test_window_edges_past_start_stale_window_and_weekend_only_window():
    default = propose_slots([], RULES, 30, "Asia/Kolkata", NOW)
    # A window that starts in the past is clamped to the notice period: nothing in the past.
    past = propose_slots([], RULES, 30, "Asia/Kolkata", NOW,
                         window_start=date(2026, 11, 1), window_end=date(2026, 12, 4))
    assert past == default and all(s > NOW for s in past)
    # A window that already ended falls back to the coming week instead of offering nothing.
    stale = propose_slots([], RULES, 30, "Asia/Kolkata", NOW,
                          window_start=date(2026, 11, 20), window_end=date(2026, 11, 25))
    assert days(stale) == [date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2)]
    # A window with no working day in it offers nothing.
    assert propose_slots([], RULES, 30, "Asia/Kolkata", NOW,
                         window_start=date(2026, 12, 5), window_end=date(2026, 12, 6)) == []


def test_invalid_guest_tz_falls_back_to_the_owners_zone():
    base = propose_slots([], RULES, 30, "Asia/Kolkata", NOW)
    for bad in ("Mars/Olympus", "", None, "asia/kolkata", "../../etc/passwd", "GMT+5:30", "IST"):
        assert propose_slots([], RULES, 30, bad, NOW) == base, bad
    assert safe_tz("asia/kolkata", "UTC").key == "UTC", "zone names are case-sensitive"
    assert safe_tz(None, "Europe/Berlin").key == "Europe/Berlin"
    assert propose_slots([], RULES, 30, "America/New_York", NOW) != base, "a real zone does change the offer"


def test_fully_busy_week_returns_fewer_than_three():
    week = dict(window_start=date(2026, 11, 30), window_end=date(2026, 12, 4))
    # Busy all week except Wed 15:00-16:30. With 15 min buffers on the 30-min grid,
    # only 15:30 fits a 30-min call, and a 60-min call (needs 15:15 exactly) does not.
    gap = [Interval(ist(2026, 11, 30, 0), ist(2026, 12, 2, 15)),
           Interval(ist(2026, 12, 2, 16, 30), ist(2026, 12, 5, 0))]
    assert propose_slots(gap, RULES, 30, "Asia/Kolkata", NOW, **week) == [ist(2026, 12, 2, 15, 30)]
    assert propose_slots(gap, RULES, 60, "Asia/Kolkata", NOW, **week) == []
    full = [Interval(ist(2026, 11, 30, 0), ist(2026, 12, 5, 0))]
    assert propose_slots(full, RULES, 30, "Asia/Kolkata", NOW, **week) == []
