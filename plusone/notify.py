"""Owner channels: Telegram (approve/decline buttons, voice notes) and Deepgram (speech).

Telegram is reached through a Custom API connector (Fly puts the bot token into the URL
path), Deepgram through its built-in connector. Approval buttons carry a random one-time
nonce, so a forged callback can't approve anything.
"""
from __future__ import annotations

import os

from .gateway import Gateway

OWNER_CHAT = os.environ.get("PLUSONE_OWNER_CHAT_ID", "")


class Telegram:
    def __init__(self, gw: Gateway, base: str, chat_id: str = OWNER_CHAT):
        self.gw, self.base, self.chat = gw, base, chat_id

    def ok(self) -> bool:
        return bool(self.base and self.chat)

    def send(self, text: str, buttons: list[tuple[str, str]] | None = None) -> None:
        if not self.ok():
            return
        body: dict = {"chat_id": self.chat, "text": text[:3900]}
        if buttons:
            body["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in buttons]]}
        self.gw.call(self.base, "POST", "/sendMessage", json=body, note="telegram send")

    def answer(self, callback_id: str, text: str) -> None:
        if self.base:
            self.gw.call(self.base, "POST", "/answerCallbackQuery",
                         json={"callback_query_id": callback_id, "text": text[:190]}, note="telegram answer")

    def edit(self, message_id: int, text: str) -> None:
        if self.ok():
            self.gw.call(self.base, "POST", "/editMessageText",
                         json={"chat_id": self.chat, "message_id": message_id, "text": text[:3900]},
                         note="telegram edit")

    def voice(self, ogg: bytes, caption: str = "") -> None:
        if self.ok():
            self.gw.call(self.base, "POST", "/sendVoice", data={"chat_id": self.chat, "caption": caption[:900]},
                         files={"voice": ("reply.ogg", ogg, "audio/ogg")}, note="telegram voice")

    def download(self, file_id: str) -> bytes:
        r = self.gw.call(self.base, "POST", "/getFile", json={"file_id": file_id}, note="telegram getFile")
        path = r.json()["result"]["file_path"]
        # Files live under /file/bot<token>/<path>; the connector adds the token.
        f = self.gw.call(self.base, "GET", f"/file/{path}",
                         note="telegram file")
        return f.content


class Deepgram:
    def __init__(self, gw: Gateway, base: str):
        self.gw, self.base = gw, base

    def listen(self, audio: bytes, mime: str = "audio/ogg") -> tuple[str, str]:
        r = self.gw.call(self.base, "POST", "/v1/listen",
                         params={"model": "nova-3", "smart_format": "true", "detect_language": "true"},
                         content=audio, headers={"Content-Type": mime}, note="deepgram listen")
        r.raise_for_status()
        ch = r.json()["results"]["channels"][0]
        return ch["alternatives"][0]["transcript"], ch.get("detected_language", "en")

    def speak(self, text: str, voice: str = "aura-2-thalia-en") -> bytes:
        r = self.gw.call(self.base, "POST", "/v1/speak",
                         params={"model": voice, "encoding": "opus", "container": "ogg"},
                         json={"text": text[:1500]}, note="deepgram speak")
        r.raise_for_status()
        return r.content
