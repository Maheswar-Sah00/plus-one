"""Owner rules and connector addresses.

No API key is ever read here. Every outside service is reached through a Fly.io
Sprites connector: code calls the gateway URL and Fly adds the credential on the way
out. Connector base URLs come from the environment, or from the gateway's own list
endpoint (see plusone.gateway.discover).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import time

GATEWAY_ROOT = os.environ.get("SPRITES_GATEWAY", "https://api.sprites.dev/v1/gateway")


@dataclass(frozen=True)
class OwnerRules:
    """The owner's booking rules. Code enforces these, not a prompt."""

    name: str = "Your Name"
    tz: str = "Asia/Kolkata"
    workdays: tuple[int, ...] = (0, 1, 2, 3, 4)  # Monday=0
    day_start: time = time(10, 0)
    day_end: time = time(19, 0)
    buffer_min: int = 15
    max_per_day: int = 4
    min_notice_hours: int = 12
    auto_max_duration_min: int = 60
    allowed_durations_min: tuple[int, ...] = (15, 20, 30, 45, 60, 90)
    # Hours (in the other person's time zone) we will propose. Avoids 3 a.m. offers.
    guest_day_start: time = time(8, 0)
    guest_day_end: time = time(20, 0)
    calendar_id: str = "primary"

    @staticmethod
    def from_dict(d: dict) -> "OwnerRules":
        d = dict(d)
        for k in ("day_start", "day_end", "guest_day_start", "guest_day_end"):
            if isinstance(d.get(k), str):
                h, m = (int(x) for x in d[k].split(":")[:2])
                d[k] = time(h, m)
        for k in ("workdays", "allowed_durations_min"):
            if k in d:
                d[k] = tuple(d[k])
        return OwnerRules(**{k: v for k, v in d.items() if k in OwnerRules.__dataclass_fields__})

    def to_json(self) -> str:
        return json.dumps({k: (v.strftime("%H:%M") if isinstance(v, time) else v)
                           for k, v in self.__dict__.items()})

    @staticmethod
    def from_env() -> "OwnerRules":
        raw = os.environ.get("PLUSONE_RULES")
        return OwnerRules.from_dict(json.loads(raw)) if raw else OwnerRules()


CONNECTOR_LABELS: dict[str, str] = {}  # gateway base URL -> connector name


@dataclass(frozen=True)
class Connectors:
    """Gateway base URLs, e.g. https://api.sprites.dev/v1/gateway/composio/conn_abc."""

    composio: str = ""
    ollama: str = ""
    jev: str = ""
    pinecone: str = ""
    box: str = ""
    pushover: str = ""
    telegram: str = ""
    deepgram: str = ""
    sprites_api: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Several connectors are Fly "Custom API" connectors (/gateway/custom_api/<id>);
        # remember which is which so the board says "composio", not "custom_api".
        for f in ("composio", "ollama", "jev", "pinecone", "box", "pushover", "telegram", "deepgram", "sprites_api"):
            base = getattr(self, f)
            if base:
                CONNECTOR_LABELS[base.rstrip("/")] = (
                    os.environ.get("PLUSONE_LLM_LABEL", "ollama") if f == "ollama" else f)

    @staticmethod
    def from_env() -> "Connectors":
        g = os.environ.get
        return Connectors(
            composio=g("CONN_COMPOSIO", ""),
            ollama=g("CONN_OLLAMA", ""),
            jev=g("CONN_JEV", ""),
            pinecone=g("CONN_PINECONE", ""),
            box=g("CONN_BOX", ""),
            pushover=g("CONN_PUSHOVER", ""),
            telegram=g("CONN_TELEGRAM", ""),
            deepgram=g("CONN_DEEPGRAM", ""),
            sprites_api=g("CONN_SPRITES_API", ""),
        )


# Composio connected-account ids (not secrets: they only name an account that the
# Fly-held project key may act on).
GMAIL_ACCOUNT = os.environ.get("COMPOSIO_GMAIL_ACCOUNT", "")
CALENDAR_ACCOUNT = os.environ.get("COMPOSIO_CALENDAR_ACCOUNT", "")
# Composio v3.1 needs the account's user id next to its connected-account id.
GMAIL_USER = os.environ.get("COMPOSIO_GMAIL_USER", "")
CALENDAR_USER = os.environ.get("COMPOSIO_CALENDAR_USER", "")
# Visitors' try-out bookings go to a demo calendar (Plus One's own), never the owner's.
TRYOUT_ACCOUNT = os.environ.get("COMPOSIO_TRYOUT_ACCOUNT", "")
TRYOUT_USER = os.environ.get("COMPOSIO_TRYOUT_USER", "")
ROLE = os.environ.get("PLUSONE_ROLE", "desk")  # "desk" or "frontdesk"
