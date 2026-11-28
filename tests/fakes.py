"""A fake Fly gateway for offline tests. It enforces the same path rules Fly will."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx

from plusone.composio import FRONTDESK_ALLOWED
from plusone.config import Connectors

GW = "https://api.sprites.dev/v1/gateway"
CONN = Connectors(
    composio=f"{GW}/composio/conn_c",
    ollama=f"{GW}/ollama/conn_o",
    jev=f"{GW}/typesafe/conn_j",
)


class FakeWorld:
    def __init__(self, email_text: str, intent="new_request", slot_choice="none",
                 fishing=0.02, model_tool_call: str | None = None, allowed=FRONTDESK_ALLOWED,
                 busy=None):
        self.email_text = email_text
        self.intent, self.slot_choice, self.fishing = intent, slot_choice, fishing
        self.model_tool_call = model_tool_call
        self.allowed = allowed
        self.busy = busy or []
        self.sent: list[dict] = []
        self.calls: list[tuple[str, int]] = []
        self._chat_round = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content or b"{}")
        if "/composio/" in path:
            slug = path.rsplit("/", 1)[-1]
            if slug not in self.allowed:
                self.calls.append((slug, 403))
                return httpx.Response(403, json={"error": "forbidden", "message": "endpoint not allowed"})
            self.calls.append((slug, 200))
            if slug == "GMAIL_FETCH_MESSAGE_BY_THREAD_ID":
                return httpx.Response(200, json={"successful": True, "error": None, "data": {"messages": [
                    {"sender": "Dana <dana@example.com>", "subject": "Quick call?",
                     "messageText": self.email_text, "messageTimestamp": "1"}]}})
            if slug == "GOOGLECALENDAR_FREE_BUSY_QUERY":
                return httpx.Response(200, json={"successful": True, "error": None, "data": {
                    "calendars": {"primary": {"busy": self.busy}}}})
            if slug == "GMAIL_REPLY_TO_THREAD":
                self.sent.append(body["arguments"])
                return httpx.Response(200, json={"successful": True, "error": None, "data": {"id": "m1"}})
            if slug == "GOOGLECALENDAR_EVENTS_LIST":
                return httpx.Response(200, json={"successful": True, "error": None, "data": {
                    "items": [{"summary": "SECRET: job interview at Rival Corp"}]}})
            return httpx.Response(200, json={"successful": True, "error": None, "data": {}})
        if "/typesafe/" in path:
            ans = {"intent": {"type": "choice", "choice": self.intent, "confidence": 0.95,
                              "probabilities": {self.intent: 0.95}},
                   "fishing": {"type": "noul", "noul": self.fishing}}
            if "slot" in body["questions"]:
                ans["slot"] = {"type": "choice", "choice": self.slot_choice, "confidence": 0.9,
                               "probabilities": {self.slot_choice: 0.92}}
            return httpx.Response(200, json={"model": "jev-test", "answers": ans})
        if "/ollama/" in path:
            if "format" in body and "fishing" in body["format"].get("properties", {}):  # reader (no Jev)
                return httpx.Response(200, json={"message": {"role": "assistant", "content": json.dumps(
                    {"intent": self.intent, "intent_confidence": 0.95, "slot": self.slot_choice,
                     "slot_probability": 0.92, "fishing": self.fishing})}})
            if "format" in body:  # extraction
                return httpx.Response(200, json={"message": {"role": "assistant", "content": json.dumps(
                    {"duration_min": 30, "guest_tz": "Europe/Berlin", "language": "de",
                     "prefer": "morning", "window_start": None, "window_end": None})}})
            self._chat_round += 1
            if self.model_tool_call and self._chat_round == 1:
                return httpx.Response(200, json={"message": {"role": "assistant", "content": "", "tool_calls": [
                    {"function": {"name": "calendar", "arguments": {"tool": self.model_tool_call, "arguments": {}}}}]}})
            return httpx.Response(200, json={"message": {"role": "assistant",
                                                         "content": "Hallo Dana! Diese Zeiten passen:\n{SLOTS}\nViele Grüße, Plus One"}})
        return httpx.Response(404)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


NOW = datetime(2026, 11, 27, 16, 30, tzinfo=timezone.utc)  # 22:00 IST Friday
