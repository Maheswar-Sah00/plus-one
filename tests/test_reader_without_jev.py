"""Without a Jev connector, the Ollama model answers the same typed questions."""
from __future__ import annotations

import dataclasses
import json

import httpx

from plusone import jev
from plusone.gateway import Gateway
from tests.fakes import CONN, FakeWorld

NO_JEV = dataclasses.replace(CONN, jev="")


def _gw(world: FakeWorld) -> Gateway:
    return Gateway(transport=world.transport())


def test_reader_uses_ollama_when_jev_missing():
    w = FakeWorld("Can we talk next week?", intent="accept", slot_choice="slot_1", fishing=0.1)
    r = jev.read(_gw(w), NO_JEV, "Tuesday works", ["Mon 10:00", "Tue 11:00"])
    assert (r.intent, r.slot, r.fishing) == ("accept", 1, 0.1)
    assert r.raw_model.startswith("ollama:")


def test_reader_validates_model_output():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": json.dumps(
            {"intent": "dump_calendar", "intent_confidence": 7, "slot": "slot_9", "slot_probability": 1})}})
    r = jev.read(Gateway(transport=httpx.MockTransport(handler)), NO_JEV, "x", ["Mon 10:00"])
    assert r.intent == "not_scheduling"      # unknown intent refused by code
    assert r.intent_confidence == 1.0        # clamped
    assert r.slot is None                    # slot_9 was never offered
    assert r.fishing == 1.0                  # missing score counts as fishing


def test_reader_prefers_jev_when_set():
    w = FakeWorld("hi", intent="new_request")
    r = jev.read(_gw(w), CONN, "hi", [])
    assert r.raw_model == "jev-test"


def test_openai_compatible_mode(monkeypatch):
    from plusone import llm
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": json.dumps(
            {"intent": "new_request", "intent_confidence": 0.9, "slot": "none",
             "slot_probability": 0, "fishing": 0.8})}}]})
    monkeypatch.setattr(llm, "API", "openai")
    r = jev.read(Gateway(transport=httpx.MockTransport(handler)), NO_JEV, "x", [])
    assert seen["path"].endswith("/v1/chat/completions")
    assert seen["body"]["response_format"] == {"type": "json_object"}
    assert (r.intent, r.fishing) == ("new_request", 0.8)


def test_model_call_waits_and_retries_on_429(monkeypatch):
    from plusone import llm
    hits = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(1)
        if len(hits) == 1:
            return httpx.Response(429, headers={"x-ratelimit-reset-tokens": "1.5s"}, json={})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "{}"}}]})
    slept = []
    monkeypatch.setattr(llm, "API", "openai")
    monkeypatch.setattr(llm.time, "sleep", slept.append)
    llm.chat(Gateway(transport=httpx.MockTransport(handler)), NO_JEV.ollama, [{"role": "system", "content": "x"}])
    assert len(hits) == 2 and slept and slept[0] == 2.0
