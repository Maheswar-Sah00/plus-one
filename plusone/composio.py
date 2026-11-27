"""Gmail and Google Calendar through the Composio connector.

Composio puts the tool name in the URL (/api/v3.1/tools/execute/<TOOL>), so Fly's
connector path rules can allow exactly one tool. The Front desk's connector allows
only free/busy, reading the thread it was handed, and replying to it.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from .gateway import Gateway
from .slots import Interval

EXECUTE = "/api/v3.1/tools/execute/{slug}"

# What each Sprite's connector allows (applied with scripts/apply_policies.py).
FRONTDESK_ALLOWED = (
    "GOOGLECALENDAR_FREE_BUSY_QUERY",
    "GMAIL_FETCH_MESSAGE_BY_THREAD_ID",
    "GMAIL_REPLY_TO_THREAD",
)
DESK_ALLOWED = FRONTDESK_ALLOWED + (
    "GOOGLECALENDAR_CREATE_EVENT",
    "GOOGLECALENDAR_DELETE_EVENT",
    "GMAIL_SEND_EMAIL",
)


class ToolFailed(Exception):
    pass


class Composio:
    def __init__(self, gw: Gateway, base: str, account_id: str, user_id: str = ""):
        self.gw, self.base, self.account_id, self.user_id = gw, base, account_id, user_id

    def execute(self, slug: str, arguments: dict) -> dict:
        body = {"connected_account_id": self.account_id, "arguments": arguments}
        if self.user_id:  # v3.1 answers 400 ConnectedAccountEntityIdRequired without it
            body["user_id"] = self.user_id
        r = self.gw.call(self.base, "POST", EXECUTE.format(slug=slug), note=slug, json=body)
        if r.status_code >= 400:
            raise ToolFailed(f"{slug}: HTTP {r.status_code}")
        body = r.json()
        if not body.get("successful", False):
            raise ToolFailed(f"{slug}: {body.get('error')}")
        data = body.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                pass
        return data if isinstance(data, dict) else {"value": data}


def _parse_dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def busy_intervals(data: dict, calendar_id: str = "primary") -> list[Interval]:
    """Pull busy ranges out of a Google freeBusy response (possibly nested by Composio)."""
    node = data
    for key in ("response_data", "data"):
        if isinstance(node, dict) and key in node and isinstance(node[key], dict):
            node = node[key]
    cals = node.get("calendars", {}) if isinstance(node, dict) else {}
    out: list[Interval] = []
    for cid, cal in cals.items():
        if calendar_id not in (cid, "*") and len(cals) > 1 and cid != calendar_id:
            continue
        for b in cal.get("busy", []):
            out.append(Interval(_parse_dt(b["start"]), _parse_dt(b["end"])))
    return out


def free_busy(c: Composio, start: datetime, end: datetime, tz: str, calendar_id: str = "primary") -> list[Interval]:
    data = c.execute("GOOGLECALENDAR_FREE_BUSY_QUERY", {
        "items": [calendar_id],
        "timeMin": start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "timeMax": end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "timeZone": tz,
    })
    return busy_intervals(data, calendar_id)
