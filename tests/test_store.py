"""The Desk's SQLite store, on a throwaway DB per test."""
import json
import sqlite3
import time
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from plusone.config import OwnerRules
from plusone.gateway import CallRecord
from plusone.rules import Decision, decide
from plusone.store import Store, mask

UTC = timezone.utc
IST = ZoneInfo("Asia/Kolkata")


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "s.db"))
    yield s
    s.db.close()


def test_mask_hides_the_local_part():
    assert mask("dana@example.com") == "d***@example.com"
    assert mask("Dana.Weber+cal@sub.example.co.uk") == "D***@sub.example.co.uk"
    assert mask("@example.com") == "***@example.com"
    assert mask("a@b@c.com") == "a***@b@c.com", "splits on the first @ only"
    assert mask("no-at-sign") == "someone"
    assert mask("") == "someone"


def test_thread_upsert_creates_then_updates_without_losing_fields(store):
    assert store.thread("t1") is None and store.offered("t1") == []
    store.upsert_thread("t1", guest_email="dana@example.com")
    t = store.thread("t1")
    assert (t["guest_email"], t["duration"], t["real_user"], t["state"]) == ("dana@example.com", 30, 1, None)
    slots = [datetime(2026, 12, 2, 9, 30, tzinfo=UTC), datetime(2026, 12, 3, 4, 30, tzinfo=UTC)]
    store.upsert_thread("t1", state="offered", duration=45,
                        offered_json=json.dumps([s.isoformat() for s in slots]))
    t2 = store.thread("t1")
    assert t2["first_seen"] == t["first_seen"] and t2["updated"] >= t["updated"]
    assert (t2["guest_email"], t2["duration"], t2["state"]) == ("dana@example.com", 45, "offered")
    assert store.offered("t1") == slots
    assert store.stats()["threads"] == 1


def test_failed_transaction_leaves_nothing_behind(store):
    with pytest.raises(RuntimeError):
        with store.tx() as db:
            db.execute("insert into kv(k,v) values('a','1')")
            raise RuntimeError("boom")
    assert store.get("a") is None
    store.put("a", "1")
    store.put("a", "2")
    assert store.get("a") == "2"


def test_latest_booking_wins_and_days_are_counted_in_the_given_zone(store):
    store.add_booking("t1", "dana@example.com", datetime(2026, 12, 2, 9, 30, tzinfo=UTC), 30, "ev1", True, None)
    store.add_booking("t1", "dana@example.com", datetime(2026, 12, 2, 20, 0, tzinfo=UTC), 45, "ev2", True, None)
    store.add_booking("t2", "eve@example.com", datetime(2026, 12, 2, 4, 30, tzinfo=UTC), 30, "ev3", False, None)
    assert store.booking_for("t1")["event_id"] == "ev2"
    assert store.booking_for("nope") is None
    # 20:00 UTC on 2 Dec is 01:30 on 3 Dec in India.
    assert store.booked_per_day(IST) == {date(2026, 12, 2): 2, date(2026, 12, 3): 1}
    assert store.booked_per_day(UTC) == {date(2026, 12, 2): 3}


def test_known_people_joins_past_guests_and_the_owners_list(store):
    assert store.known_people() == set()
    store.add_booking("t1", "dana@example.com", datetime(2026, 12, 2, 9, 30, tzinfo=UTC), 30, "ev1", True, None)
    store.add_booking("t2", "dana@example.com", datetime(2026, 12, 3, 9, 30, tzinfo=UTC), 30, "ev2", True, None)
    assert store.known_people() == {"dana@example.com"}
    store.put("known_people", json.dumps(["boss@example.com"]))
    assert store.known_people() == {"dana@example.com", "boss@example.com"}


def test_a_mixed_case_known_person_is_still_known(store):
    store.put("known_people", json.dumps(["Boss@Example.com"]))
    start = datetime(2026, 12, 2, 15, 0, tzinfo=IST).astimezone(UTC)
    now = datetime(2026, 11, 27, 22, 0, tzinfo=IST).astimezone(UTC)
    v = decide(start, 30, OwnerRules(tz="Asia/Kolkata"), now, "boss@example.com", store.known_people(), {}, [])
    assert v.decision is Decision.AUTO, v.reasons


def test_approval_nonce_works_exactly_once(store):
    payload = {"guest": "dana@example.com", "start": "2026-12-02T09:30:00+00:00", "duration": 30}
    store.add_approval("n1", "t1", payload, ["dana@example.com is new to you"])
    a = store.take_approval("n1")
    assert a["thread_id"] == "t1"
    assert json.loads(a["payload"]) == payload
    assert json.loads(a["reasons"]) == ["dana@example.com is new to you"]
    assert store.take_approval("n1") is None, "a second tap does nothing"
    assert store.take_approval("forged") is None
    assert store.db.execute("select status from approvals where nonce='n1'").fetchone()["status"] == "used"
    with pytest.raises(sqlite3.IntegrityError):  # a used nonce can't be re-armed
        store.add_approval("n1", "t1", payload, [])
    assert store.take_approval("n1") is None


def test_stats_from_empty_to_counted(store):
    assert store.stats() == {"booked_total": 0, "booked_real": 0, "threads": 0, "blocked_total": 0,
                             "median_cc_to_invite_s": None, "cost_today_usd": 0.0}
    t = time.time()
    start = datetime(2026, 12, 2, 9, 30, tzinfo=UTC)
    store.add_booking("t1", "a@x.com", start, 30, "e1", True, t - 300)
    store.add_booking("t2", "b@x.com", start, 30, "e2", True, t - 74)
    store.add_booking("t3", "c@x.com", start, 30, "e3", False, t - 10)   # a visitor's try-out
    store.add_booking("t4", "d@x.com", start, 30, "e4", True, None)      # no cc time known
    store.upsert_thread("t1")
    store.upsert_thread("t2")
    for status in (403, 200, 403, 599):
        store.record_call(CallRecord(t, "frontdesk", "composio", "POST", "/x", status, 5))
    store.put("cost_today_usd", "0.0123")
    s = store.stats()
    assert (s["booked_total"], s["booked_real"], s["threads"], s["blocked_total"]) == (4, 3, 2, 2)
    assert s["median_cc_to_invite_s"] == pytest.approx(74, abs=5)
    assert s["cost_today_usd"] == 0.0123


def test_feed_and_calls_keep_newest_last_with_a_limit_and_truncation(store):
    for i in range(5):
        store.event("offered", f"line {i}", thread="19bf77729bcb3a44ffff", lang="deu")
    rows = store.recent("feed", 3)
    assert [r["text"] for r in rows] == ["line 2", "line 3", "line 4"]
    assert (rows[0]["thread"], rows[0]["lang"]) == ("19bf77729bcb3a44", "de")
    store.event("refused", "x" * 500)
    assert len(store.recent("feed", 1)[0]["text"]) == 200
    store.record_call(CallRecord(time.time(), "desk", "composio", "POST", "/p" * 200, 403, 12, "n" * 100))
    c = store.recent("calls", 10)[-1]
    assert (len(c["path"]), len(c["note"]), c["status"]) == (200, 80, 403)
    with pytest.raises(AssertionError):
        store.recent("threads", 5)
