"""Owner notes (plusone/memory.py) and owner channels (plusone/notify.py).

Every request goes through plusone.gateway.Gateway with an httpx.MockTransport, so
these check the exact shape that would leave through Fly's connectors.
"""
import json

import httpx
import pytest

from plusone.config import Connectors
from plusone.gateway import Gateway
from plusone.memory import Box, People, Prefs, parse_prefs
from plusone.notify import Deepgram, Telegram
from plusone.slots import safe_tz

from .fakes import CONN, FakeWorld
from .test_desk import make_desk

TG = "https://api.sprites.dev/v1/gateway/custom_api/tg1"
DG = "https://api.sprites.dev/v1/gateway/deepgram/dg1"
BOX = "https://api.sprites.dev/v1/gateway/box/bx1"
PC = "https://api.sprites.dev/v1/gateway/pinecone/pc1"


class Recorder:
    """A MockTransport handler that keeps every request it saw."""

    def __init__(self, respond=None):
        self.requests: list[httpx.Request] = []
        self.respond = respond or (lambda req: httpx.Response(200, json={"ok": True}))

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        return self.respond(req)

    def gw(self) -> Gateway:
        return Gateway(role="desk", transport=httpx.MockTransport(self))

    def tails(self, base: str) -> list[str]:
        root = httpx.URL(base).path
        return [r.url.path[len(root):] for r in self.requests]


# --- parse_prefs ------------------------------------------------------------------

def test_parse_prefs_reads_only_the_simple_lines():
    note = "\n".join([
        "# dana@example.com",
        "Prefer : Morning",
        "duration: 45 min",           # not a bare number: ignored
        "DURATION: 45",
        "prefer: night",              # not a known time of day: keeps morning
        "   tz:   Europe/Berlin   ",
        "name: Dana Weber",
        "- prefer: evening",          # a bullet, not a setting
        "- 2026-12-02 10:00 30 min (booked by Plus One)",
        "Notes: likes duration: 90 calls",
    ])
    assert parse_prefs(note) == Prefs(prefer="morning", duration=45, tz="Europe/Berlin", name="Dana Weber")
    assert parse_prefs("name: " + "X" * 200).name == "X" * 80
    assert parse_prefs("prefer: afternoon\nprefer: evening").prefer == "evening", "the last valid line wins"


def test_parse_prefs_leaves_zone_checks_to_code_downstream():
    assert parse_prefs("") == Prefs()
    assert parse_prefs("just some text\nwith: colons") == Prefs()
    p = parse_prefs("tz: Mars/Olympus")
    assert p.tz == "Mars/Olympus"
    assert safe_tz(p.tz, "Asia/Kolkata").key == "Asia/Kolkata"


def test_odd_digits_in_a_note_do_not_crash_parsing():
    superscript_two = chr(0xB2)
    assert parse_prefs("duration: 4" + superscript_two + "\nprefer: morning").prefer == "morning"


# --- notes reaching the Desk ----------------------------------------------------

def _desk_with_note(tmp_path, monkeypatch, note: str):
    desk, store, _ = make_desk(tmp_path, {"w": FakeWorld("x")})
    desk.conn = Connectors(composio=CONN.composio, box=BOX)
    monkeypatch.setattr(desk.box, "read_note", lambda email: note)
    return desk, store


def test_note_prefs_reach_the_job_for_a_thread_the_desk_has_not_stored(tmp_path, monkeypatch):
    desk, _ = _desk_with_note(tmp_path, monkeypatch, "prefer: morning\nduration: 45\n")
    job = desk._job("19bf77729bcb3a44", "dana@example.com")
    assert (job.prefer_hint, job.duration_hint) == ("morning", 45)


def test_note_duration_survives_the_thread_row_created_first(tmp_path, monkeypatch):
    desk, store = _desk_with_note(tmp_path, monkeypatch, "prefer: morning\nduration: 45\n")
    store.upsert_thread("19bf77729bcb3a44", guest_email="dana@example.com")  # as _handle_thread does
    assert desk._job("19bf77729bcb3a44", "dana@example.com").duration_hint == 45


# --- Telegram ---------------------------------------------------------------------

def test_telegram_send_shapes_and_silence_without_a_chat():
    rec = Recorder()
    tg = Telegram(rec.gw(), TG, chat_id="111")
    tg.send("x" * 5000, buttons=[("Book it", "ok:n1"), ("Decline", "no:n1")])
    tg.send("plain")
    first, second = (json.loads(r.content) for r in rec.requests)
    assert rec.tails(TG) == ["/sendMessage", "/sendMessage"] and rec.requests[0].method == "POST"
    assert first["chat_id"] == "111" and len(first["text"]) == 3900
    assert first["reply_markup"] == {"inline_keyboard": [[{"text": "Book it", "callback_data": "ok:n1"},
                                                          {"text": "Decline", "callback_data": "no:n1"}]]}
    assert "reply_markup" not in second
    # No owner chat or no connector: nothing is sent, nothing fails.
    no_chat = Telegram(rec.gw(), TG, chat_id="")
    no_chat.send("hi")
    no_chat.edit(1, "x")
    no_chat.voice(b"OggS")
    Telegram(rec.gw(), "", chat_id="111").send("hi")
    assert len(rec.requests) == 2
    # Answering a button press needs only the connector (the callback id names the chat).
    no_chat.answer("cb9", "ok")
    assert rec.tails(TG)[-1] == "/answerCallbackQuery"


def test_telegram_answer_edit_voice_and_download_shapes():
    def respond(req):
        if req.url.path.endswith("/getFile"):
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voice/file_7.oga"}})
        if "/file/" in req.url.path:
            return httpx.Response(200, content=b"OggS-voice-note")
        return httpx.Response(200, json={"ok": True})

    rec = Recorder(respond)
    tg = Telegram(rec.gw(), TG, chat_id="111")
    tg.answer("cb1", "y" * 300)
    tg.edit(42, "Booked")
    tg.voice(b"OggS", caption="c" * 1000)
    assert tg.download("f1") == b"OggS-voice-note"
    assert rec.tails(TG) == ["/answerCallbackQuery", "/editMessageText", "/sendVoice", "/getFile",
                             "/file/voice/file_7.oga"]
    assert json.loads(rec.requests[0].content) == {"callback_query_id": "cb1", "text": "y" * 190}
    assert json.loads(rec.requests[1].content) == {"chat_id": "111", "message_id": 42, "text": "Booked"}
    voice = rec.requests[2]
    assert voice.headers["content-type"].startswith("multipart/form-data")
    assert b'name="chat_id"\r\n\r\n111' in voice.content and b'filename="reply.ogg"' in voice.content
    assert b"c" * 900 in voice.content and b"c" * 901 not in voice.content
    assert json.loads(rec.requests[3].content) == {"file_id": "f1"} and rec.requests[4].method == "GET"


# --- Deepgram ---------------------------------------------------------------------

def test_deepgram_listen_and_speak_shapes():
    def respond(req):
        if req.url.path.endswith("/v1/listen"):
            ch = {"alternatives": [{"transcript": "find 30 minutes with Dana"}]}
            if req.headers["content-type"] == "audio/webm":
                ch["detected_language"] = "hi"
            return httpx.Response(200, json={"results": {"channels": [ch]}})
        return httpx.Response(200, content=b"OggS-reply")

    rec = Recorder(respond)
    dg = Deepgram(rec.gw(), DG)
    assert dg.listen(b"\x00audio") == ("find 30 minutes with Dana", "en"), "no language detected -> en"
    assert dg.listen(b"\x00", mime="audio/webm")[1] == "hi"
    listen = rec.requests[0]
    assert listen.url.path == "/v1/gateway/deepgram/dg1/v1/listen"
    assert dict(listen.url.params) == {"model": "nova-3", "smart_format": "true", "detect_language": "true"}
    assert listen.headers["content-type"] == "audio/ogg" and listen.content == b"\x00audio"
    assert dg.speak("z" * 2000) == b"OggS-reply"
    speak = rec.requests[2]
    assert dict(speak.url.params) == {"model": "aura-2-thalia-en", "encoding": "opus", "container": "ogg"}
    assert json.loads(speak.content) == {"text": "z" * 1500}
    with pytest.raises(httpx.HTTPStatusError):
        Deepgram(Recorder(lambda req: httpx.Response(500)).gw(), DG).listen(b"a")


# --- Box and Pinecone -------------------------------------------------------------

def test_box_finds_notes_case_insensitively_and_uploads_a_version_or_a_new_file():
    def respond(req):
        p = req.url.path
        if p.endswith("/2.0/folders/fold1/items"):
            return httpx.Response(200, json={"entries": [
                {"type": "folder", "name": "eve@example.com.md", "id": "dir9"},   # same name, not a file
                {"type": "file", "name": "Dana@Example.com.md", "id": "f1"}]})
        if p.endswith("/2.0/files/f1/content"):
            return httpx.Response(200, text="prefer: morning\n")
        return httpx.Response(201, json={})

    rec = Recorder(respond)
    box = Box(rec.gw(), BOX, folder_id="fold1")
    assert box.read_note("dana@example.com") == "prefer: morning\n"
    assert dict(rec.requests[0].url.params) == {"limit": "1000", "fields": "id,name,type"}
    assert box.read_note("eve@example.com") == ""
    box.write_note("dana@example.com", "v2")
    box.write_note("eve@example.com", "first note")
    uploads = [r for r in rec.requests if r.method == "POST"]
    assert [u.url.path.split("/bx1", 1)[1] for u in uploads] == ["/upload/2.0/files/f1/content",
                                                                 "/upload/2.0/files/content"]
    assert b"attributes" not in uploads[0].content
    assert b'{"name":"eve@example.com.md","parent":{"id":"fold1"}}' in uploads[1].content
    before = len(rec.requests)
    assert Box(rec.gw(), BOX, folder_id="").read_note("dana@example.com") == ""
    Box(rec.gw(), "", folder_id="fold1").write_note("dana@example.com", "x")
    assert len(rec.requests) == before, "an unconfigured Box makes no calls"


def test_pinecone_upsert_and_search_shapes():
    def respond(req):
        if req.url.path.endswith("/search"):
            return httpx.Response(200, json={"result": {"hits": [
                {"_id": "dana@example.com", "_score": 0.91, "fields": {"email": "dana@example.com"}},
                {"_id": "eve@example.com", "_score": 0.4, "fields": {}}]}})
        return httpx.Response(200, json={})

    rec = Recorder(respond)
    people = People(rec.gw(), PC, index="idx")
    people.upsert("dana@example.com", "n" * 5000, "Dana Weber")
    up = rec.requests[0]
    assert up.url.path.endswith("/indexes/idx/records/namespaces/people/upsert")
    assert up.headers["content-type"] == "application/x-ndjson" and up.content.endswith(b"\n")
    record = json.loads(up.content)
    assert record["_id"] == record["email"] == "dana@example.com"
    assert record["text"].startswith("Dana Weber dana@example.com\n") and len(record["text"]) == 4000
    assert people.find("Dana", k=2) == [{"email": "dana@example.com", "score": 0.91},
                                        {"email": "eve@example.com", "score": 0.4}]
    assert json.loads(rec.requests[1].content) == {"query": {"inputs": {"text": "Dana"}, "top_k": 2},
                                                   "fields": ["email"]}
    assert People(Recorder(lambda req: httpx.Response(500)).gw(), PC).find("Dana") == []
    assert People(rec.gw(), "").find("Dana") == [] and len(rec.requests) == 2
